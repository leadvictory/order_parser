import os
import json
import time
import shutil
from seleniumbase import SB
from urllib.parse import urlparse, parse_qs
import csv

MAPPING_FILE = "orders/order_mapping.csv"

PENDING_DIR = "orders/pending"
PROCESSED_DIR = "orders/processed"
FAILED_DIR = "orders/failed"

INTERVAL_SECONDS = 60
ITEMS_PER_BATCH = 10

os.makedirs(PENDING_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)
os.makedirs(FAILED_DIR, exist_ok=True)
os.makedirs(os.path.dirname(MAPPING_FILE), exist_ok=True)


def save_order_mapping(old_order, new_order):
    file_exists = os.path.exists(MAPPING_FILE)

    with open(MAPPING_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)

        if not file_exists:
            writer.writerow(["old_order", "new_order"])

        writer.writerow([old_order, new_order])


def chunk_list(data, chunk_size):
    for i in range(0, len(data), chunk_size):
        yield data[i:i + chunk_size]


def extract_credentials_from_filename(file_path):
    """
    Expected filename format:
    username___password___anything.json

    Example:
    600100___Will#2001!___153-030326_20260416_194501.json
    """
    filename = os.path.basename(file_path)
    name_without_ext = os.path.splitext(filename)[0]

    parts = name_without_ext.split("___", 2)
    if len(parts) < 3:
        raise ValueError(
            f"Invalid filename format for credentials: {filename}. "
            f"Expected username___password___rest.json"
        )

    username = parts[0].strip()
    password = parts[1].strip()

    if not username or not password:
        raise ValueError(f"Missing username or password in filename: {filename}")

    return username, password


def login(sb, username, password):
    sb.open("https://www.swiedi.com/willand/b2b.html")

    sb.switch_to_frame('frame[name="Main"]')
    sb.type('input[name="txtUserID"]', username)
    sb.type('input[name="txtPassword"]', password)
    sb.click('input[type="submit"]')
    sb.switch_to_default_content()
    sb.sleep(5)


def clear_order(sb):
    """
    After login, open My Order and clear the current cart.
    Confirms the "Are you sure you want to clear the order ?" popup.
    """
    sb.switch_to_default_content()
    sb.switch_to_frame('frame[name="Main"]')
    sb.switch_to_frame('frame[name="menu"]')
    sb.wait_for_element('a#lnk6', timeout=15)
    sb.click('a#lnk6')
    sb.sleep(3)

    sb.switch_to_parent_frame()
    sb.switch_to_frame('frame[name="content"]')
    sb.wait_for_element('a[href*="mode=ClearOrder"]', timeout=15)

    # confirm() blocks a normal click until OK is pressed, so schedule the
    # click and accept the popup from the driver thread.
    sb.execute_script(
        """
        var el = document.querySelector('a[href*="mode=ClearOrder"]');
        if (!el) { throw new Error('Clear Order link not found'); }
        setTimeout(function() { el.click(); }, 800);
        """
    )
    alert_text = sb.accept_alert(timeout=15)
    print(f"Clear order popup: {alert_text}")
    if "clear the order" not in (alert_text or "").lower():
        raise Exception(f"Unexpected clear-order popup: {alert_text}")
    sb.sleep(3)
    sb.switch_to_default_content()
    return alert_text


def add_items_batch(sb, batch):
    """
    Add up to 10 items using Quick Entry page.
    Remove rows with known item errors, then Accept again.
    """
    sb.open("https://www.swiedi.com/willand/webshop.php?mode=quick")
    sb.sleep(3)

    for idx, entry in enumerate(batch, start=1):
        sb.type(f'input[name="item{idx}"]', str(entry["item"]))
        sb.type(f'input[name="qty{idx}"]', str(entry["qty"]))

    sb.click('input[type="submit"][value="Accept"]')
    sb.sleep(3)

    # Successful Quick Entry closes itself and expects a popup opener.
    # Opened directly, that closer page stays up and hides the item rows.
    page_source = ""
    try:
        page_source = sb.get_page_source()
    except Exception:
        page_source = ""
    if "opener.location.href" in page_source and "window.close()" in page_source:
        sb.open("https://www.swiedi.com/willand/webshop.php?mode=ShowOrder")
        sb.sleep(2)
        return

    bad_rows = []
    bad_keywords = [
        "discontinued",
        "item already exists",
        "invalid",
        "not found",
    ]

    for idx in range(1, len(batch) + 1):
        try:
            row_selector = f'input[name="item{idx}"]'
            if not sb.is_element_visible(row_selector):
                continue

            row_element = sb.find_element(row_selector)
            tr = row_element.find_element("xpath", "./ancestor::tr")
            tds = tr.find_elements("tag name", "td")

            if not tds:
                continue

            msg = tds[-1].text.strip().lower()
            if any(keyword in msg for keyword in bad_keywords):
                print(f"Row {idx} has issue: {msg}")
                bad_rows.append(idx)

        except Exception as e:
            print(f"Could not inspect row {idx}: {e}")

    if bad_rows:
        for idx in bad_rows:
            try:
                sb.click(f'input[onclick="clear_entry({idx});"]')
                sb.sleep(1)
            except Exception as e:
                print(f"Could not remove row {idx}: {e}")

        sb.click('input[type="submit"][value="Accept"]')
        sb.sleep(3)

    sb.sleep(1)

def select_by_value_or_text(sb, selector, target):
    if not target:
        return False

    target = target.strip().lower()

    select_el = sb.find_element(selector)
    options = select_el.find_elements("tag name", "option")
    parsed = []

    for option in options:
        value = (option.get_attribute("value") or "").strip()
        text = (option.text or "").strip()
        parsed.append((value, text))

        if (
            value.lower() == target or
            text.lower() == target
        ):
            sb.select_option_by_value(selector, value)
            return True

    prefix_matches = [
        value for value, text in parsed
        if text.lower().startswith(target) or value.lower() == target
    ]
    if len(prefix_matches) == 1 and prefix_matches[0]:
        sb.select_option_by_value(selector, prefix_matches[0])
        return True

    contains_matches = [
        value for value, text in parsed
        if target in text.lower()
    ]
    if len(contains_matches) == 1 and contains_matches[0]:
        sb.select_option_by_value(selector, contains_matches[0])
        return True

    return False


def open_checkout(sb):
    """Open checkout and wait until the Ship To dropdown is on the page."""
    sb.switch_to_default_content()

    handles = list(sb.driver.window_handles)
    if handles:
        sb.driver.switch_to.window(handles[0])
        for extra in handles[1:]:
            try:
                sb.driver.switch_to.window(extra)
                sb.driver.close()
            except Exception:
                pass
        sb.driver.switch_to.window(handles[0])

    for attempt in range(1, 3):
        sb.open("https://www.swiedi.com/willand/webshop.php?mode=Checkout")
        sb.sleep(2)
        try:
            sb.wait_for_element('select[name="txtShipto"]', timeout=15)
            sb.wait_for_element('input[name="txtCustPO"]', timeout=15)
            return
        except Exception as e:
            print(f"Checkout form not ready on attempt {attempt}: {e}")
            print(f"Checkout URL: {sb.get_current_url()}")

    raise Exception(
        "Checkout Ship To dropdown was not available. "
        f"URL: {sb.get_current_url()}"
    )


def checkout_order(sb, order):
    open_checkout(sb)

    address1 = (order.get("address1") or "").strip()
    city = (order.get("city") or "").strip()
    state = (order.get("state") or "").strip()
    zip_code = (order.get("zip") or "").strip()
    terms = (order.get("terms") or "").strip()
    freight = (order.get("freight") or "").strip()
    order_type = (order.get("order_type") or "").strip()
    ship_to = (order.get("ship_to") or "").strip()
    ship_via = (order.get("ship_via") or "").strip()

    # Changing Ship To reloads checkout and clears PO, email, and terms.
    # Select it before filling the rest of the form.
    if ship_to:
        current_ship_to = (sb.get_attribute('select[name="txtShipto"]', "value") or "").strip()
        if current_ship_to.lower() != ship_to.lower():
            found = select_by_value_or_text(
                sb,
                'select[name="txtShipto"]',
                ship_to
            )

            if not found:
                print(f"Ship To not found: {ship_to}")
            else:
                sb.sleep(2)
                sb.wait_for_element('input[name="txtCustPO"]', timeout=20)
                sb.wait_for_element('select[name="txtShipto"]', timeout=20)
        print("ShipTo updated")

    sb.type('input[name="txtCustPO"]', str(order.get("order_number", "")))
    sb.type('input[name="txtEmail"]', "info@stevenwillandinc.com")

    if terms:
        found = select_by_value_or_text(
            sb,
            'select[name="txtTerms_cd"]',
            terms
        )

        if not found:
            print(f"Payment terms To not found: {terms}")
        print("Payment terms updated")
    # if freight:
    #     sb.select_option_by_value('select[name="txtTerms_cd"]', freight) 
    if order_type:
        order_type = order_type.strip().lower()

        select_el = sb.find_element('select[name="txtPayment"]')
        options = select_el.find_elements("tag name", "option")

        matched_value = None

        for option in options:
            value = option.get_attribute("value")

            if value and value.strip().lower() == order_type:
                matched_value = value
                break

        if matched_value:
            sb.select_option_by_value(
                'select[name="txtPayment"]',
                matched_value
            )
    if ship_via:
        ship_via = ship_via.strip().lower()

        select_el = sb.find_element('select[name="txtShipVia"]')
        options = select_el.find_elements("tag name", "option")

        matched_value = None

        for option in options:
            value = (option.get_attribute("value") or "").strip()
            text = (option.text or "").strip()

            if (
                value.lower() == ship_via or
                text.lower() == ship_via
            ):
                matched_value = value
                break

        if matched_value:
            sb.select_option_by_value(
                'select[name="txtShipVia"]',
                matched_value
            )
            print(f"Selected Ship Via: {matched_value}")
        else:
            print(f"Ship Via not found: {ship_via}")
        print("ShipVia updated")
    if address1:
        sb.clear('input[name="txtShipAdr1"]')
        sb.type('input[name="txtShipAdr1"]', address1)

    if state:
        sb.select_option_by_value('select[name="txtShipState"]', state)

    if city:
        sb.clear('input[name="txtShipCity"]')
        sb.type('input[name="txtShipCity"]', city)

    if zip_code:
        sb.clear('input[name="txtShipZip"]')
        sb.type('input[name="txtShipZip"]', zip_code)

    sb.select_option_by_value('select[name="txtPayment"]', 'On Account')

    po_value = (sb.get_value('input[name="txtCustPO"]') or "").strip()
    email_value = (sb.get_value('input[name="txtEmail"]') or "").strip()
    if not po_value or not email_value:
        raise Exception("Checkout PO or email was cleared before submit")

    sb.click('input#btnAccept')
    sb.sleep(8)

    # current_url = sb.driver.current_url
    # print("Redirect URL:", current_url)

    # parsed = urlparse(current_url)
    # params = parse_qs(parsed.query)
    # new_order_number = params.get("ordnum", [None])[0]

    # if not new_order_number:
    #     raise Exception("Failed to extract new order number from Swiedi")

    return True


def upload_order(order_file, username, password):
    with open(order_file, "r", encoding="utf-8") as f:
        order = json.load(f)

    items = [
        {"item": i["sku"], "qty": i["quantity"]}
        for i in order.get("order_lines", [])
        if i.get("sku") and i.get("quantity")
    ]

    if not items:
        raise Exception("No valid items found in order_lines")

    print(f"Using login: {username}")
    print(f"Total items to upload: {len(items)}")

    with SB() as sb:
        login(sb, username, password)
        clear_order(sb)

        batches = list(chunk_list(items, ITEMS_PER_BATCH))
        print(f"Total batches: {len(batches)}")

        for batch_index, batch in enumerate(batches, start=1):
            print(f"Adding batch {batch_index}/{len(batches)} with {len(batch)} items")
            add_items_batch(sb, batch)

        result = checkout_order(sb, order)
        print(f"Swiedi order create result: {result}")

        # old_order_number = order.get("order_id") or order.get("order_number")
        # save_order_mapping(old_order_number, new_order_number)

        # print(f"Mapping saved: {old_order_number} -> {new_order_number}")


def worker_loop():
    print("Swiedi worker started")

    while True:
        files = [
            f for f in os.listdir(PENDING_DIR)
            if f.endswith(".json")
        ]

        for file in files:
            full_path = os.path.join(PENDING_DIR, file)

            try:
                print(f"Processing {file}")

                username, password = extract_credentials_from_filename(full_path)
                upload_order(full_path, username, password)

                shutil.move(
                    full_path,
                    os.path.join(PROCESSED_DIR, file)
                )
                print(f"Uploaded {file}")

            except Exception as e:
                print(f"Failed {file}: {e}")
                shutil.move(
                    full_path,
                    os.path.join(FAILED_DIR, file)
                )

        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    worker_loop()