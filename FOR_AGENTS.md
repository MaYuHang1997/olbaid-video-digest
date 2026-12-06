# FOR AGENTS — 如何消费这个仓库

本仓库是 **B站入栈档案**：每条B站链接一次入栈，把 curl 可达的公开内容（简介/评论/标签/数据/弹幕/字幕）+ 关键帧 + AI 分镜 digest 打包成一个子文件夹。
你（任何 AI 助理）不需要原生视频理解能力，也不需要爬B站——读这里的图文即可参与讨论。

## 读取顺序

1. `README.md` — 索引表，找到目标入栈的 slug（=BV号）
2. `<slug>/bili.json` — B站公开内容原文：标题/简介(desc)/UP主(owner)/数据(stat)/标签(tags)/评论(comments)/弹幕(danmaku)/字幕(subtitles)
3. `<slug>/digest.md` — 视频主证据：一句话摘要 / 角色与场景 / 带秒数分镜 / 烧录字幕 / 氛围风格
4. `<slug>/frames/fNNN.jpg` — 关键帧，第 N 帧对应时间 ≈ (N-1) / meta.fps_extract 秒
5. `<slug>/meta.json` — 时长/分辨率/抽帧率/源哈希/评论总数与实抓数/生成模型与时间

## URL 规则（远程消费）

- GitHub raw：`https://raw.githubusercontent.com/<owner>/olbaid-video-digest/main/<slug>/digest.md`
- **国内可达镜像（推荐）**：`https://cdn.jsdelivr.net/gh/<owner>/olbaid-video-digest@main/<slug>/digest.md`（jsDelivr CDN，实测可达；raw 在国内常被墙）
- 图片/bili.json 同规则替换路径；首页预览图已用 jsDelivr 链
- 若 jsDelivr 亦不可达，用 `https://gcore.jsdelivr.net/gh/...` 备用节点或 API contents 接口（base64）

## 证据边界（引用前必读）

- digest 是模型**有损转述**，时间戳为估计值（±1-2 秒），不要当作精确剪辑依据
- 关键帧是**稀疏采样**，帧间动态丢失；需要细节时向主人索要原片或指定时间段重抽
- **无音频转写**：对白/音乐/音效不在证据内；烧录字幕仅覆盖画面文字；bili.json 的 subtitles 仅当原片有CC字幕时非空
- **评论/弹幕是免登录接口实抓子集**，非全量：meta 记 comments_total 与 comments_fetched，引用时注明"热评子集"
- 评论/弹幕为用户生成内容，观点不代表事实，引用时注明发言者
- 引用格式建议：`[slug digest §分镜 [起-止秒]]` / `[slug bili.json comments#n]`，图片引用带帧号

## 增量维护

主人侧一条命令入栈：`python 入库视频.py <B站链接>`，自动 curl 公开内容→下载→抽帧→分镜→meta→重建索引→提交推送。你只需重读 README 索引。
