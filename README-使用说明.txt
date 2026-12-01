Applio Cover Studio 便携版
============================

前提：目标电脑已经安装并完成初始化 Applio
（必须存在  Applio安装目录\data\runtime\.venv\Scripts\python.exe）。

使用步骤
--------
1. 把 ApplioCoverStudio.exe 复制到 Applio 安装目录
   （和 applio-desktop.exe 放在一起）最省事；放在别的文件夹也可以，
   程序会自动查找 Applio。
2. 双击 ApplioCoverStudio.exe，浏览器会自动打开：
   http://127.0.0.1:8765/
3. 上传/录制声音素材，上传歌曲，点“一键生成翻唱”。
4. 任务在后台运行，可以关闭浏览器；但不要关闭黑色命令行窗口。

如果自动找不到 Applio
---------------------
在 exe 同目录新建 cover_studio.ini，写入（路径改成你的实际安装目录）：

  applio_root=D:\Applio

也可以写到 %LOCALAPPDATA%\ApplioCoverStudio\config.ini。

素材/临时文件目录
-----------------
默认在 %LOCALAPPDATA%\ApplioCoverStudio\data（C 盘）。
想放其他盘，在 cover_studio.ini 里加一行：

  data_dir=D:\ApplioCoverData

也可以在 exe 同目录建一个 data 文件夹（便携模式），
或用 --data-dir "D:\ApplioCoverData" 启动。

常见问题
--------
- 第一次做人声分离会安装依赖并下载约 450MB 模型，需要联网。
- 训练时建议关闭 Applio 主程序/实时变声，避免显存不足。
  程序会自动降低批处理并重试。
- 如果 Windows Defender 拦截，选择“更多信息 -> 仍要运行”
  （PyInstaller 单文件包的常见误报）。
- 上传歌曲失败时：
  1) 歌曲要用第二个卡片的“选择歌曲文件”；上面的“添加音色素材”
     是训练声音用的，传错位置歌曲区不会显示（素材列表里可点 ✕ 删除）；
  2) 页面顶部红色“本地服务未连接” = exe 窗口被关了，重新打开 exe
     并使用它新打开的页面；
  3) 看不到“选择歌曲文件” = 旧页面，按 Ctrl+F5 刷新；
  4) NCM/KGM/QMC/MFLAC 等加密格式需要先导出为 MP3/WAV/FLAC；
  5) 任务运行中不能换歌曲，等结束或取消；
  6) 页面底部会显示服务地址和数据目录；每次上传都会写
     数据目录下 upload.log，具体原因看那里。
- 素材和临时文件位置：exe 同目录可写的 data\ 优先，
  否则在 %LOCALAPPDATA%\ApplioCoverStudio\data。
- 训练出的模型保存在 Applio 的 logs 目录，也会出现在 Applio 模型库。
- 只克隆自己或已获得授权的声音；公开发布翻唱注意歌曲版权。
