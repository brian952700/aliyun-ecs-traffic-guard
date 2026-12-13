#!/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C.UTF-8
umask 022
name=aliyun-ecs-traffic-guard
app=/opt/$name
units=/etc/systemd/system
sha=d3750909b4176885091dec39cc23db09b45f9742ba2255b94065f766954a668d
url=https://raw.githubusercontent.com/brian952700/aliyun-ecs-traffic-guard/main/guard.py

main() {
if (( EUID != 0 )); then
    echo '请使用 root 运行，或在命令前加 sudo。' >&2
    exit 1
fi
if [[ ! -d /run/systemd/system || ! -f /etc/debian_version ]]; then
    echo '需要以 systemd 为 PID 1 的 Debian 系统。' >&2
    exit 1
fi
if (( $(systemctl --version | awk 'NR==1 {print $2}') < 247 )); then
    echo '需要 systemd 247 或更高版本。' >&2
    exit 1
fi
tmp=$(mktemp -d)
trap 'rm -f -- "$tmp/guard.py"; rmdir -- "$tmp"' EXIT
echo '正在检查系统依赖…'
missing=()
for pkg in python3 python3-venv ca-certificates curl; do
    if [[ $(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null || true) != 'install ok installed' ]]; then
        missing+=("$pkg")
    fi
done
if (( ${#missing[@]} )); then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
fi
curl -fsSL --proto '=https' --retry 3 --connect-timeout 15 --max-time 90 "$url" -o "$tmp/guard.py"
echo "$sha  $tmp/guard.py" | sha256sum -c -
install -d -m 0755 "$app"
install -d -m 0700 "/etc/$name"
python3 -m venv "$app/venv"
"$app/venv/bin/python" -I -m pip --disable-pip-version-check install --no-input \
    'aliyun-python-sdk-core==2.16.1' 'aliyun-python-sdk-ecs==4.24.83'
"$app/venv/bin/python" -I "$tmp/guard.py" --configure
install -m 0644 "$tmp/guard.py" "$app/guard.py"
cat > /usr/local/bin/ecs-guard <<'CLI'
#!/bin/sh
exec /opt/aliyun-ecs-traffic-guard/venv/bin/python -I /opt/aliyun-ecs-traffic-guard/guard.py "$@"
CLI
chmod 0755 /usr/local/bin/ecs-guard

cat > "$units/$name.service" <<UNIT
[Unit]
Description=Check Alibaba Cloud CDT traffic and manage one ECS instance
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
DynamicUser=yes
LoadCredential=config.json:/etc/$name/config.json
ExecStart=/usr/local/bin/ecs-guard --apply
TimeoutStartSec=50s
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
LimitCORE=0
UNIT

cat > "$units/$name.timer" <<UNIT
[Unit]
Description=Check Alibaba Cloud traffic every minute

[Timer]
OnCalendar=*-*-* *:*:00
AccuracySec=1s
Unit=$name.service

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now "$name.timer"
systemctl is-active --quiet "$name.timer"
echo '安装完成，每分钟自动检查一次。'
echo '只读检查    ecs-guard --check'
echo '重新配置    ecs-guard --configure'
echo "查看日志    journalctl -u $name.service -n 30 --no-pager"
echo "暂停定时    systemctl disable --now $name.timer"
}

# 先读完整个函数，再从终端读取交互输入，兼容 curl | bash。
main </dev/tty
