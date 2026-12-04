module.exports = {
  apps: [
    {
      name: "order-parser-app",
      script: "app.py",
      cwd: __dirname,
      interpreter: "C:\\Users\\Administrator.WIN-DU5FFE6K86S\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      autorestart: true,
      watch: false,
      time: true,
    },
    {
      name: "order-email-parser",
      script: "email_parser.py",
      cwd: __dirname,
      interpreter: "C:\\Users\\Administrator.WIN-DU5FFE6K86S\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      autorestart: true,
      watch: false,
      time: true,
    },
  ],
};
