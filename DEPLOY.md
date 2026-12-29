# Rocky Linux 部署指南

以下步骤适用于将 BiliViewer 部署到阿里云 Rocky Linux 8/9 轻型云服务器，并开启「登录一次记住 30 天」的密码保护。

## 1. 准备目录与 Python 环境

在服务器上安装 Python（系统自带 Python 3.9+ 或推荐安装 Python 3.11）并创建虚拟环境：

```bash
sudo mkdir -p /opt/biliviewer
sudo chown -R $USER:$USER /opt/biliviewer
```

将本地 `E:\biliviewer` 下的文件上传到 `/opt/biliviewer`（如果希望保留本地已缓存的视频与未读状态，可一并上传 `data/biliviewer.db`）。

```bash
cd /opt/biliviewer
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

## 2. 配置 systemd 后台常驻与访问密码

编辑 `deploy/biliviewer.service`，将 `BILIVIEWER_PASSWORD` 改为你自己的密码，然后安装并启动服务：

```bash
sudo cp /opt/biliviewer/deploy/biliviewer.service /etc/systemd/system/biliviewer.service
sudo systemctl daemon-reload
sudo systemctl enable --now biliviewer
sudo systemctl status biliviewer
```

## 3. 配置 Nginx 反向代理与 HTTPS

1. 将 `deploy/nginx.conf` 中的 `bili.example.com` 和 SSL 证书路径替换为你的实际域名与证书：

```bash
sudo cp /opt/biliviewer/deploy/nginx.conf /etc/nginx/conf.d/biliviewer.conf
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
```

2. **Rocky Linux SELinux 放行**（若启用了 SELinux，必须允许 Nginx 访问本机 8765 端口，否则会报 502）：

```bash
sudo setsebool -P httpd_can_network_connect 1
```

3. 在阿里云安全组与服务器防火墙放行 `80` / `443` 端口（无需放行 `8765` 端口，仅限本机 Nginx 访问更安全）：

```bash
sudo firewall-cmd --permanent --add-service=http
sudo firewall-cmd --permanent --add-service=https
sudo firewall-cmd --reload
```

## 4. 使用建议

- 首次从手机或电脑浏览器访问 `https://你的域名` 时输入密码，服务端会签发 **30 天有效** 的 `HttpOnly` HMAC 会话 Cookie（即使重启服务也无需重新登录；若修改了 `BILIVIEWER_PASSWORD`，所有旧会话会立即失效）。
- 建议在看板右上角 **「设置」** 中把 **「后台定时自动检查更新」** 设为 `每 1 小时` 或 `每 2 小时`，这样随时打开页面都是已拉取好的最新未读列表。
