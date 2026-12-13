# 阿里云 ECS 流量守护

在一台常在线的 Debian 主机上，每分钟查询一次阿里云 CDT 累计公网用量，并按原脚本的 180 GiB 阈值管理一台 ECS。只操作配置的实例，不删除实例。

| CDT 返回的合计用量 | 指定 ECS 的状态 | 操作 |
| --- | --- | --- |
| 低于 180 GiB | 已停止 | 开机，包括手动关停的实例 |
| 达到或超过 180 GiB | 运行中 | 正常关机，禁止强制关机 |
| 其他状态或已满足条件 | 启动中、停止中等 | 等待下次检查 |
| 流量缺失、空列表、实例不匹配或查询失败 | 任意 | 本次不操作，记录错误 |

**请部署在另一台常在线的主机上。** 如果安装在被控 ECS 上，它关机后就无法再运行定时任务。维护期间需要保持关机时，请先暂停定时器。

## 推荐一键安装命令

适用于以 systemd 启动的 Debian 12 / 13。需要可交互的 SSH 或本机终端，以及对 Debian 软件源、GitHub Raw、PyPI 和阿里云 API 的网络访问。先用 `sudo -i` 切换至 root，已经是 root 可直接复制以下整行。

```bash
curl -fsSL https://raw.githubusercontent.com/brian952700/aliyun-ecs-traffic-guard/main/install.sh | bash
```

如果提示找不到 `curl` 或缺少 CA 证书，先执行以下命令，再运行上面的安装命令。

```bash
apt-get update && apt-get install -y curl ca-certificates
```

<details>
<summary>可选：下载并校验安装脚本的 SHA-256 后再执行</summary>

```bash
apt-get update && apt-get install -y ca-certificates curl && (f=$(mktemp) && trap 'rm -f "$f"' EXIT && curl -fsSL --retry 3 https://raw.githubusercontent.com/brian952700/aliyun-ecs-traffic-guard/main/install.sh -o "$f" && echo "54d01eab69582c445b6e4a93901eff96f93e242eaad7bbc1fc521cc638753560  $f" | sha256sum -c - && bash "$f")
```

</details>

安装器会校验 Python 文件，按需安装 Python 3、venv、证书和两个阿里云 SDK，使用独立虚拟环境。安装前也可以先阅读 [安装脚本](install.sh) 和 [主程序](guard.py)。

按提示依次输入以下四项。

1. AccessKey ID，输入时隐藏。
2. AccessKey Secret，输入时隐藏。
3. 地域 ID，直接回车默认使用 `cn-hongkong`。
4. ECS 实例 ID，形如 `i-...`。

首次安装会先查询流量和实例状态，显示计划操作。核对无误输入 `y` 后保存配置并启用定时器，下一分钟开始自动执行。只读检查不会验证实际开关机权限。再次配置时，回车保留原值，取消或校验失败时保留原配置。

## 权限与统计口径

- 请使用专用 RAM 身份，按需授权 `cdt:ListCdtInternetTraffic`、`ecs:DescribeInstances`、`ecs:StartInstances` 和 `ecs:StopInstances`，尽可能将开关机权限限定到目标实例。请勿在仓库、Issue 或聊天中粘贴密钥。
- 配置以明文保存在部署机的 `/etc/aliyun-ecs-traffic-guard/config.json`，目录权限 0700，文件 0600。systemd 通过 LoadCredential 将配置提供给临时服务用户。程序安装在 `/opt/aliyun-ecs-traffic-guard`。
- 沿用原脚本的计算方式，将 [CDT 接口](https://help.aliyun.com/zh/actiontrail/product-overview/audit-events-of-cdt) 返回的全部 `TrafficDetails[].Traffic` 按字节求和，除以 1024³ 得到 GiB。未按实例或地域筛选，也未自行按月清零。其他资源用量可能影响判断。首次请与 CDT 控制台核对。
- 用量更新和停机都可能有延迟，无法保证零超额或停止所有计费。如果新周期没有明细，脚本会等待有效数据，必要时请核对控制台并手动启动。明确返回零字节时按低于阈值处理。

## 日常管理

以下命令用 root 执行。定时器每分钟整点触发，开机自动启用。单次服务超时为 50 秒。

```bash
# 只读检查，显示计划操作
ecs-guard --check

# 修改四项配置，已运行的定时器会在下次执行时读取新值
ecs-guard --configure

# 检查下次执行时间和最近日志
systemctl list-timers --all aliyun-ecs-traffic-guard.timer
journalctl -u aliyun-ecs-traffic-guard.service -n 30 --no-pager

# 暂停，维护时先确认本轮已结束
systemctl disable --now aliyun-ecs-traffic-guard.timer
systemctl is-active aliyun-ecs-traffic-guard.service

# 恢复
systemctl enable --now aliyun-ecs-traffic-guard.timer
```

如需卸载，先停用定时器和服务，再移除对应的两个 systemd 单元、`/usr/local/bin/ecs-guard` 和上面列出的程序及配置目录，最后运行 `systemctl daemon-reload`。卸载不会改变 ECS 状态。

## 开发与测试

在项目目录中运行离线测试，无需真实凭证。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install aliyun-python-sdk-core==2.16.1 aliyun-python-sdk-ecs==4.24.83
.venv/bin/python -m unittest -v
bash -n install.sh
```

修改 `guard.py` 后请同步更新安装脚本中的 SHA-256。修改安装脚本后请同步更新上方安装命令的 SHA-256，并保持 LF 换行。
