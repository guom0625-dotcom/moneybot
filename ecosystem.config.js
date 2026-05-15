module.exports = {
  apps: [
    {
      name: "main",
      script: ".venv/bin/python",
      args: "main.py",
      cwd: "/root/projects/moneybot",
      watch: false,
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
