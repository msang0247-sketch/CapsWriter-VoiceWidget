# CapsWriter 中文语音小浮窗（终末地风格）

给开源项目 [HaujetZhao/CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline) 做的桌面交互层：**点一下麦克风开始说话，说完再点一下手动结束，本地离线识别后自动粘贴回刚才的输入框。**

核心识别模型与程序来自 CapsWriter-Offline v2.6，本仓库只提供「语音小浮窗」交互层、ChatGPT 友好的本地配置和热词，不是重写识别核心。

## 它解决了什么

很多人现在的用法是：**用微信 / DeepSeek 语音输入 → 复制 → 粘贴到 ChatGPT**。

这个小浮窗把这几步合并成一步：在任意输入框放好光标，点一下浮窗说话，说完再点一下，识别结果直接粘回刚才的输入框。

- 点一下开始，停顿、静音都不会自动结束；说完再点一下手动结束
- 不用按住 `CapsLock`，不用切窗口
- 本地离线识别，不联网、免费、不限次数
- 不只在 ChatGPT：**微信、DeepSeek、浏览器、记事本等所有能粘贴的输入框都能用**
- 小巧置顶、可拖动、不挡屏，位置自动记忆
- 右键菜单：置顶 / 自动粘贴 / 复制上次结果 / 退出

## 下载

### 方式一：完整增强版（推荐，解压即用）

包含官方 CapsWriter-Offline v2.6 程序 + Qwen3-ASR-1.7B-q5_k 模型 + ffmpeg + 调好的配置/热词 + 语音小浮窗 exe 和源码 + 使用说明，约 2.4GB。

- 夸克网盘（国内下载快，无需提取码）：https://pan.quark.cn/s/1c9f59755c03
- GitHub Releases：https://github.com/msang0247-sketch/CapsWriter-VoiceWidget/releases/latest

> GitHub 单个 Release 附件上限 2GB，所以完整包拆成了 `CapsWriter-GPT-Full-v2.6-part1.zip` 和 `CapsWriter-GPT-Full-v2.6-part2.zip` 两个分卷。
>
> 下载后把 **两个 zip 都解压到同一个目录**（例如 `D:\CapsWriter-GPT`），会合并成一个完整文件夹。只解压其中一个会缺少模型或程序。

### 方式二：轻量小浮窗包（约 33MB）

只想更新小浮窗，或已经装好官方 CapsWriter-Offline v2.6：

- 下载 Releases 里的 `CapsWriter-GPT-VoiceWidget-light-v2.6.zip`
- 先安装官方 [CapsWriter-Offline v2.6 Releases](https://github.com/HaujetZhao/CapsWriter-Offline/releases)
- 把轻量包里的文件解压覆盖到官方程序所在目录
- 双击 `启动语音输入.bat` 或 `语音小浮窗.exe`

## 怎么用

1. 把完整增强版文件夹解压到普通目录（例如 `D:\CapsWriter-GPT`，不要只读目录）。
2. 双击 **`启动语音输入.bat`** 或 **`语音小浮窗.exe`**；首次启动会自动拉起本地服务并加载模型，等约 8~15 秒。
3. 先在 ChatGPT / 微信 / DeepSeek / 浏览器等任意输入框里放好光标。
4. 点浮窗上的麦克风开始说话（录音时显示计时，停顿不会自动停）。
5. 说完**再点一下浮窗**手动结束 → 本地识别 → 自动粘贴回刚才的输入框。

如果目标窗口以管理员身份运行，浮窗也需要右键「以管理员身份运行」。

## 常见问题

- **第一次说话要等几秒**：首次冷启动约 3~6 秒，热身后通常 1 秒内出字。
- **麦克风没反应**：Windows 设置 → 隐私和安全性 → 麦克风，允许桌面应用访问；检查默认输入设备。
- **被 SmartScreen / 杀毒拦截**：PyInstaller 打包的常见误报，点「更多信息 → 仍要运行」或添加信任；不放心可以直接运行源码。
- **文件转录提示未检测到 FFmpeg**：确保 `ffmpeg.exe` / `ffprobe.exe` 与程序在同一目录。
- **只想用原来的 CapsLock 模式**：双击 `一键启动-GPT语音输入.bat`。

## 源码运行

需要 Python 3.12：

```powershell
pip install pillow numpy sounddevice psutil
python 语音小浮窗.py
```

## 实测说明

- 本机 RTX 4060 Laptop 8GB + Qwen3-ASR-1.7B-q5_k 文件回放：8 段合成普通话样本 8/8 内容正确，2 处术语小瑕疵由热词修正。
- 热身后服务端推理约 0.4~0.9 秒/条；这是收齐音频后的推理时间，不是从点击到上屏的端到端延迟。
- 自动粘贴已在本机自建目标窗口做过端到端验证；不同电脑、麦克风和应用版本体验可能不同。

## 版权与致谢

- 识别核心、模型与官方发行包：[HaujetZhao/CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，MIT License，版权归原作者所有。
- 本仓库只包含额外的桌面浮窗交互层与本地配置整理，同样以 MIT License 分享；使用前请自行备份重要数据。