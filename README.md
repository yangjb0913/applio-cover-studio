# Applio Cover Studio

[![Release](https://github.com/yangjb0913/applio-cover-studio/actions/workflows/release.yml/badge.svg)](https://github.com/yangjb0913/applio-cover-studio/actions/workflows/release.yml)
[![GitHub release](https://img.shields.io/github/v/release/yangjb0913/applio-cover-studio)](https://github.com/yangjb0913/applio-cover-studio/releases)

一个本地小界面：上传/录制自己的声音 + 上传歌曲 → 一键训练音色并生成翻唱。
它直接调用本机已经安装好的 Applio 引擎，所有处理都在本地完成。

> 本仓库只包含界面与调度代码，**不包含 Applio 本体、模型或分离权重**。
> 使用前请先安装并初始化 [Applio](https://github.com/IAHispano/Applio)。
> 这是一个非官方工具，与 Applio 项目没有隶属关系。

## 启动与下载

### 下载 exe

从 [Releases](https://github.com/yangjb0913/applio-cover-studio/releases) 下载最新的
`ApplioCoverStudio-*-windows.zip`。仓库源码不包含 exe，exe 由 Release 工作流构建。

### 从源码运行

双击 `run.bat`，或执行 `python server.py`，浏览器会自动打开
`http://127.0.0.1:8765/`。源码版需要 Python 3.10+；实际训练/推理仍然调用
本机 Applio 的虚拟环境。

### 使用 exe

双击 `ApplioCoverStudio.exe`（从 Releases 解压，或自己构建）。exe 会自动查找
Applio；如果找不到，在 exe 旁边放一个 `cover_studio.ini`：

```ini
applio_root=D:\Applio
data_dir=D:\ApplioCoverData
```

也可以放在 `%LOCALAPPDATA%\ApplioCoverStudio\config.ini`，或用命令行：

```bat
ApplioCoverStudio.exe --applio-root "D:\Applio" --data-dir "D:\ApplioCoverData"
```

如果 8765 被占用，会自动使用 8766、8767……重复启动会直接打开已有窗口。

### 素材/临时文件放哪里

默认在 `%LOCALAPPDATA%\ApplioCoverStudio\data`（C 盘）。想放其他盘，任选一种：

1. 在 exe 同目录新建 `cover_studio.ini`，写 `data_dir=D:\ApplioCoverData`；
2. 或设置环境变量 `COVER_STUDIO_DATA=D:\ApplioCoverData`；
3. 或用命令行 `--data-dir "D:\ApplioCoverData"`；
4. 便携用法：在 exe 同目录建一个 `data\` 文件夹，程序会自动使用它。

已经放在 C 盘的素材不会自动搬走；关闭程序后把
`%LOCALAPPDATA%\ApplioCoverStudio\data` 复制到新目录即可。

## 在另一台电脑上使用 exe

1. 那台电脑先安装并**完成初始化** Applio（确保 `data\runtime\.venv` 存在）。
2. 把 `ApplioCoverStudio.exe` 复制到 Applio 安装目录（和
   `applio-desktop.exe` 同级）最省事；放在其他位置也可以自动查找。
3. 双击运行。第一次做人声分离会安装依赖并下载约 450 MB 模型，需要联网。
4. 训练时建议关闭 Applio 主程序，避免抢显存；程序检测到显存不足会自动
   降低批处理并重试。
5. 如果 Windows Defender 拦截单文件 exe（PyInstaller 常见误报），选择
   “更多信息 → 仍要运行”即可。

数据位置：如果 exe 同目录有可写的 `data\`，素材和临时文件放那里；否则放
`%LOCALAPPDATA%\ApplioCoverStudio\data`。训练出的模型始终保存在 Applio 的
`logs` 目录。

## 使用流程

1. **音色素材**：拖入音频文件，或点“开始录音”用麦克风录制。
   - 建议 5 分钟以上，安静环境、无伴奏、无混响。
   - 说话 + 清唱都放一些，唱歌素材对翻唱效果帮助最大。
2. **歌曲**：上传带人声的完整歌曲（MP3/WAV/FLAC 等）。
3. **生成**：填音色名称，点“一键生成翻唱”。
   - 首次会先训练音色（取决于素材量、轮数和显卡，可能数小时），然后自动：
     分离人声/伴奏 → 转换人声 → 与伴奏混音 → 输出 WAV/MP3。
   - 建议先用 100 轮左右试听，满意后再增加轮数重训。
   - 训练时请关闭 Applio 主程序/实时变声，避免抢占显存。
   - 训练完成后，以后翻唱其他歌曲可以在“使用音色”里选择已训练模型，
     跳过训练，只需几分钟。
4. 生成完成后可试听、下载，也可以试听转换后的人声、原始人声和伴奏。

## 注意

- 任务在后台运行：可以关闭浏览器，重新打开地址即可继续查看；
  但**不要关闭启动 Cover Studio 的命令行窗口**，否则任务会中断。
- 首次做“人声分离”会自动安装少量依赖（约 1–2 分钟），并下载
  约 450 MB 的分离模型到 `data/runtime/rvc/models/uvr/`，之后离线可用。
- 6 GB 显存建议：采样率 40k、批处理 4；如果提示显存不足，程序会自动
  降到 2 并开启梯度检查点重试，也可以在高级设置里手动降低。
- 训练出的模型保存在 Applio 的 `logs` 目录里，因此也会出现在 Applio 的
  “模型库 / 转换音频”中，两边可以共用。
- 只克隆自己或已获得授权的声音；公开发布翻唱时请注意歌曲版权。

## 上传失败/没有反应怎么办

1. **歌曲要传到第二个卡片**：点“要翻唱的歌曲”里的 **“选择歌曲文件”**。
   上面的 **“添加音色素材”** 是训练你的声音用的，传错位置歌曲区不会显示；
   传错了可以在素材列表点 `✕` 删除，再传到歌曲区。
2. 页面顶部出现红色“本地服务未连接”：说明 exe 的命令行窗口被关了。
   重新双击 exe，并使用它**新打开**的浏览器页面（端口可能不是 8765）。
3. 看不到“选择歌曲文件”按钮、页面底部没有“数据目录”：说明浏览器里是旧页面，
   按 `Ctrl+F5` 强制刷新，或直接用 exe 新打开的页面。
4. 提示“任务运行中”：等当前任务结束或点“取消任务”后再上传。
5. 提示“加密音乐格式”：NCM/KGM/QMC/MFLAC 等需要先在音乐软件里
   导出为 MP3/WAV/FLAC。
6. 提示“文件太大”：单个文件上限 1 GB，建议先转换为 MP3。
7. 页面底部会显示当前服务地址和数据目录；确认数据目录是预期的位置。
8. 每次上传都会记录到数据目录下的 `upload.log`，失败也会记录具体原因。
   如果仍然上传后没有歌曲，把 `upload.log` 最后几行发给开发者即可定位。
9. 文件选择框不限制格式：MP4/MKV 等视频也可以直接选，工具会提取其中的音频。
10. 音色素材如果超过 5 分钟，页面会提醒“这段音频较长”，帮你发现是否传错区域。

## 从源码构建 exe

```bat
python -m pip install -r requirements-build.txt
python build.py --version dev
```

生成文件：`dist\ApplioCoverStudio.exe`。

构建会打包 `static/` 界面；exe 本身不包含 torch/模型，运行时仍然使用目标
电脑上 Applio 的 `.venv`。

## 手动发布版本

仓库自带 GitHub Actions 工作流：`.github/workflows/release.yml`。

1. 打开仓库的 **Actions → Release → Run workflow**。
2. 填写版本号，例如 `v1.0.0`；可选择是否标记为 pre-release。
3. 工作流会在 Windows 上构建 exe，打包
   `ApplioCoverStudio-<版本>-windows.zip`，并创建对应的 GitHub Release。

也可以本地打标签：

```bat
git tag v1.0.0
git push origin v1.0.0
```

## 文件位置

```
server.py                 本地服务与任务调度
static/index.html         单页界面
run.bat                   源码版启动脚本
build.py                  PyInstaller 构建脚本
requirements-build.txt    构建依赖
cover_studio.ini.example  配置模板（applio_root / data_dir）
.github/workflows/        GitHub Actions 发布工作流
```

运行时的素材和临时文件不在仓库里：优先放 exe/源码目录下可写的 `data\`，
否则放 `%LOCALAPPDATA%\ApplioCoverStudio\data`。训练出的模型保存在 Applio 的
`logs` 目录。

## License

MIT。详见 [LICENSE](LICENSE)。
