<img width="1750" height="916" alt="biliviewer" src="https://github.com/user-attachments/assets/35e5b9b5-ef43-4ba2-a69a-54a1697352db" />

# BiliViewer v1.0.0 · B站频道更新聚合看板

轻量级自托管 B 站 UP 主投稿更新看板，支持桌面与移动端浏览、夜间休眠定时巡检、钉钉机器人与浏览器桌面弹窗提醒。

## 本地快速启动（Windows）

1. 安装 Python 3.9+：前往 https://www.python.org/downloads/ 下载安装，**安装界面务必勾选 `Add python.exe to PATH`**。
2. 在本目录打开命令行（文件夹地址栏输入 `cmd` 回车），安装唯一依赖：
   ```bat
   pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
   ```
3. 将关注的 B 站频道链接写入 `list.txt`（或启动后在网页「频道管理」粘贴链接 / 上传浏览器书签 HTML 导入）。
4. 双击 `启动看板.bat`（或运行 `python app.py`），浏览器自动打开 `http://127.0.0.1:8765`。

## 云服务器部署

详见 `DEPLOY.md`。

本项目仅用于个人学习与自托管信息聚合，内置低频请求节流；使用时请遵守目标平台服务条款，勿用于高频抓取或商业用途。
