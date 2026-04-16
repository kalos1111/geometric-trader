"""Deploy script — runs locally, SSHes into VPS and sets everything up."""

import sys
import paramiko

HOST = "134.199.196.167"
USER = "root"
PASSWORD = "$Freedom4mE"
REPO = "https://github.com/kalos1111/geometric-trader.git"
PROJECT_DIR = "/root/geometric-trader"


def ssh_exec(client, cmd, label=""):
    if label:
        print(f"  [{label}]")
    stdin, stdout, stderr = client.exec_command(cmd, timeout=120)
    out = stdout.read().decode()
    err = stderr.read().decode()
    if out.strip():
        print(out.strip())
    if err.strip() and "WARNING" not in err.upper():
        print(f"  stderr: {err.strip()}")
    return out, err


def main():
    print(f"Connecting to {HOST}...")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PASSWORD, timeout=15)
    print("Connected.\n")

    # 1. Clone or pull repo
    ssh_exec(c, f"""
        if [ -d {PROJECT_DIR} ]; then
            cd {PROJECT_DIR} && git pull origin master
        else
            git clone {REPO} {PROJECT_DIR}
        fi
    """, "clone/pull repo")

    # 2. Install Python deps
    ssh_exec(c, f"""
        cd {PROJECT_DIR} && \
        pip3 install -e '.[data,api]' --break-system-packages -q 2>&1 | tail -5
    """, "install deps")

    # 3. Create .env file
    ssh_exec(c, f"""
        cat > {PROJECT_DIR}/.env << 'ENVEOF'
POLYGON_API_KEY=
ANTHROPIC_API_KEY=
GT_LOG_LEVEL=INFO
ENVEOF
    """, "create .env")

    # 4. Create startup script
    ssh_exec(c, f"""
        cat > {PROJECT_DIR}/start.sh << 'SCRIPTEOF'
#!/bin/bash
cd {PROJECT_DIR}
export PYTHONPATH={PROJECT_DIR}/src

# Kill existing processes
pkill -f "geometric_trader.cli" 2>/dev/null || true
sleep 2

# Start dashboard + live trading
nohup python3 -m geometric_trader.cli dashboard --port 8787 > /var/log/geometric-trader.log 2>&1 &
echo "Started. PID: $!"
SCRIPTEOF
        chmod +x {PROJECT_DIR}/start.sh
    """, "create start.sh")

    # 5. Create stop script
    ssh_exec(c, f"""
        cat > {PROJECT_DIR}/stop.sh << 'SCRIPTEOF'
#!/bin/bash
pkill -f "geometric_trader.cli" 2>/dev/null
echo "Stopped."
SCRIPTEOF
        chmod +x {PROJECT_DIR}/stop.sh
    """, "create stop.sh")

    # 6. Create cron schedule (8am-4:30pm ET = 12:00-20:30 UTC, Mon-Fri)
    ssh_exec(c, f"""
        (crontab -l 2>/dev/null | grep -v geometric-trader; echo "
# Geometric Trader — market hours (ET)
0 12 * * 1-5 {PROJECT_DIR}/start.sh >> /var/log/geometric-trader-cron.log 2>&1
30 20 * * 1-5 {PROJECT_DIR}/stop.sh >> /var/log/geometric-trader-cron.log 2>&1
") | crontab -
    """, "set up cron")

    # 7. Open firewall
    ssh_exec(c, "ufw allow 8787/tcp 2>/dev/null || true", "open firewall")

    # 8. Start it now
    ssh_exec(c, f"{PROJECT_DIR}/start.sh", "start bot")

    # 9. Verify
    import time
    time.sleep(3)
    out, _ = ssh_exec(c, "curl -s http://localhost:8787/api/account 2>/dev/null || echo 'NOT_READY'", "verify")

    c.close()

    print(f"\n{'='*50}")
    print(f"  Dashboard: http://{HOST}:8787")
    print(f"  Logs:      ssh root@{HOST} tail -f /var/log/geometric-trader.log")
    print(f"  Schedule:  Mon-Fri 8am-4:30pm ET (auto)")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
