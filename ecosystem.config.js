module.exports = {
  apps: [
    {
      name: "main",
      script: ".venv/bin/python",
      args: "main.py",
      cwd: "/root/projects/moneybot",
      // Watch source code only — don't restart for runtime artifacts.
      watch: ["main.py", "config.py", "handlers", "services", "monitor"],
      ignore_watch: [
        "charts",
        "data",
        "logs",
        "*.log",
        "__pycache__",
        ".venv",
        ".git",
      ],
      // Wait 3s after a file change before restarting; lets you save
      // multiple files (or finish typing) without 5 restarts in a row.
      watch_options: {
        followSymlinks: false,
      },
      watch_delay: 3000,
      // Give the bot up to 60s to finish the current analysis on shutdown
      // (Gemini calls can take 15-30s).
      kill_timeout: 60000,
      // Don't restart more than every 10s even if the file keeps changing.
      min_uptime: "10s",
      max_restarts: 20,
      autorestart: true,
      env: {
        PYTHONUNBUFFERED: "1",
      },
    },
  ],
};
