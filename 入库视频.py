# -*- coding: utf-8 -*-
"""视频入库命令：本地文件或B站链接 -> 关键帧 + Qwen4分镜digest + meta + 首页索引
用法: python 入库视频.py <本地路径|B站链接> [--slug 名称] [--repo 仓库根]
幂等：frames 非空跳过抽帧；digest.md 存在跳过生成；meta/README 每次重建。
"""
import base64, hashlib, json, os, re, subprocess, sys, time, urllib.request

BASE = r'D:\Documents\qwen-agent\mnBD53Auzt\default'
FF = os.path.join(BASE, 'ffmpeg', 'ffmpeg.exe')
FFP = os.path.join(BASE, 'ffmpeg', 'ffprobe.exe')
PY = sys.executable
REPO = os.path.dirname(os.path.abspath(__file__))
SERVER = 'http://127.0.0.1:8082'

def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', **kw)
    return r

def probe(video):
    r = run([FFP, '-v', 'error', '-show_entries',
             'format=duration:stream=codec_type,width,height', '-of', 'json', video])
    j = json.loads(r.stdout)
    dur = float(j['format']['duration'])
    v = next((s for s in j['streams'] if s.get('codec_type') == 'video'), {})
    return dur, v.get('width'), v.get('height')

def health():
    try:
        urllib.request.urlopen(SERVER + '/health', timeout=3)
        return True
    except Exception:
        return False

def bili_meta(url):
    """抓取B站标题/UP主/上传日期用于署名；失败返回空字典不阻断入库"""
    env = dict(os.environ)
    env['PYTHONPATH'] = os.path.join(BASE, 'video-tools')
    r = subprocess.run([PY, '-m', 'yt_dlp', '--no-warnings', '--skip-download',
                        '--print', '%(title)s\t%(uploader)s\t%(uploader_id)s\t%(upload_date)s',
                        url], env=env, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=120)
    if r.returncode != 0 or not r.stdout.strip():
        return {}
    parts = r.stdout.strip().splitlines()[-1].split('\t')
    while len(parts) < 4:
        parts.append('')
    return {'bili_title': parts[0], 'bili_uploader': parts[1],
            'bili_uploader_id': parts[2], 'bili_upload_date': parts[3]}

def main():
    args = [a for a in sys.argv[1:]]
    slug = None; repo = REPO
    if '--slug' in args:
        i = args.index('--slug'); slug = args[i+1]; del args[i:i+2]
    if '--repo' in args:
        i = args.index('--repo'); repo = args[i+1]; del args[i:i+2]
    src = args[0]

    # 1) 输入归一：链接先下载 + 抓署名元数据
    source_url = None
    attribution = {}
    if src.startswith('http'):
        source_url = src
        attribution = bili_meta(src)
        if attribution:
            print('attribution:', attribution.get('bili_title'), '|', attribution.get('bili_uploader'))
        dl = os.path.join(BASE, 'video-tools', '下载B站.py')
        r = run([PY, dl, src, os.path.join(BASE, 'video-tools', 'downloads')])
        if r.returncode != 0:
            print('DOWNLOAD FAIL:', r.stdout[-400:], r.stderr[-400:]); sys.exit(1)
        video = r.stdout.strip().splitlines()[-1]
    else:
        video = os.path.abspath(src)
    if not os.path.exists(video):
        print('VIDEO NOT FOUND:', video); sys.exit(1)

    if not slug:
        slug = re.sub(r'[^\w.-]', '_', os.path.splitext(os.path.basename(video))[0])
    vdir = os.path.join(repo, slug)
    fdir = os.path.join(vdir, 'frames')
    os.makedirs(fdir, exist_ok=True)

    dur, w, h = probe(video)
    # 自适应抽帧率：视觉预算约40 token/秒视频，长视频自动降采样防超上下文
    fps = round(min(2.0, max(0.1, 40.0 / dur)), 2)
    print(f'slug={slug} dur={dur:.1f}s {w}x{h} fps={fps}')

    # 2) 抽帧（幂等）
    if not any(f.endswith('.jpg') for f in os.listdir(fdir)):
        r = run([FF, '-y', '-v', 'error', '-i', video, '-vf', f'fps={fps}', '-q:v', '2',
                 os.path.join(fdir, 'f%03d.jpg')])
        if r.returncode != 0:
            print('FFMPEG FAIL:', r.stderr[-300:]); sys.exit(1)
    frames = sorted(f for f in os.listdir(fdir) if f.endswith('.jpg'))
    print('frames:', len(frames))

    # 3) digest（幂等）
    dpath = os.path.join(vdir, 'digest.md')
    if not os.path.exists(dpath):
        if not health():
            print('SERVER 8082 DOWN — 先启动 Qwen4 服务再跑'); sys.exit(2)
        with open(video, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode()
        prompt = (
            '你是视频分镜员。请把这个视频嚼碎，输出 Markdown，包含：\n'
            '## 一句话摘要\n## 角色与场景\n## 分镜（按时间顺序，每条格式：`[起-止秒] 画面描述`，尽量给准确秒数）\n'
            '## 烧录字幕（画面里出现的文字，逐条带出现秒数；没有就写"无"）\n'
            '## 氛围与风格\n只输出 Markdown，不要多余解释。'
        )
        body = {"model": "qwen4", "messages": [{"role": "user", "content": [
            {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + b64}},
            {"type": "text", "text": prompt}]}],
            "max_tokens": 3000, "stream": False, "mm_processor_kwargs": {"fps": fps}}
        req = urllib.request.Request(SERVER + '/v1/chat/completions',
            data=json.dumps(body).encode('utf-8'), headers={'Content-Type': 'application/json'})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=900) as r:
            res = json.load(r)
        content = res['choices'][0]['message']['content']
        # 署名头：标题/UP主/来源/AI标识（版权配套）
        head = []
        if attribution.get('bili_title'):
            head.append(f"> **原片**：{attribution['bili_title']}")
        if attribution.get('bili_uploader'):
            head.append(f"> **UP主/版权方**：{attribution['bili_uploader']}（B站 UID {attribution.get('bili_uploader_id','')}）")
        if source_url:
            head.append(f"> **来源**：{source_url}")
        head.append('> **AI 生成内容**：以下分镜由 Qwen4-35B-A3B 转述，时间戳为估计值；版权归原作者/版权方所有，详见 [COPYRIGHT.md](../COPYRIGHT.md)')
        content = '\n'.join(head) + '\n\n' + content
        with open(dpath, 'w', encoding='utf-8') as f:
            f.write(content)
        print(f'digest generated in {time.time()-t0:.0f}s, usage={res.get("usage",{}).get("total_tokens")}')
    else:
        print('digest exists, skip')

    # 4) meta（重建）
    sha = hashlib.sha256()
    with open(video, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            sha.update(chunk)
    meta = {
        'slug': slug, 'source_file': os.path.basename(video), 'source_url': source_url,
        'source_sha256': sha.hexdigest().upper(), 'duration_sec': round(dur, 2),
        'width': w, 'height': h, 'fps_extract': fps, 'fps_digest': fps,
        'frames': len(frames),
        'model': 'Qwen4-35B-A3B (UD-IQ4_XS, ROCm10+MTP, local llama.cpp b13002)',
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S+08:00'),
        'note': 'digest 为有损转述,时间戳为模型估计;关键帧由 ffmpeg 固定间隔抽取,非模型输出;无音频转写',
    }
    meta.update(attribution)
    with open(os.path.join(vdir, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # 5) README 索引（重建）
    entries = []
    for name in sorted(os.listdir(repo)):
        mp = os.path.join(repo, name, 'meta.json')
        if os.path.isfile(mp):
            with open(mp, encoding='utf-8') as f:
                entries.append(json.load(f))
    lines = [
        '# 视频分镜库 (Video Digest Repo)', '',
        '把视频嚼碎成任何 AI 助理都能消费的形态：**关键帧（图）+ 带时间戳分镜（文）+ 烧录字幕（文）**。',
        '没有原生视频通道的助理/朋友，读图文即可参与讨论。', '',
        '- 消费协议（给 AI 助理）：[FOR_AGENTS.md](FOR_AGENTS.md)',
        '- 生产管道：Qwen4-35B-A3B 本地原生视频理解 + ffmpeg 抽帧，`入库视频.py` 一条命令增量维护',
        '- ⚠️ 有损声明：分镜为模型转述、时间戳为估计值；关键帧为稀疏采样；不含音频转写', '',
        '## 索引', '',
        '| 视频 | 标题 | UP主/版权方 | 时长 | 帧数 | 分镜 | 来源 |',
        '|---|---|---|---|---|---|---|',
    ]
    for e in entries:
        src_label = f"[链接]({e['source_url']})" if e.get('source_url') else e['source_file']
        title = e.get('bili_title') or e['slug']
        up = e.get('bili_uploader') or '（本地/未署名）'
        lines.append(f"| {e['slug']} | {title} | {up} | {e['duration_sec']}s | {e['frames']} | [digest]({e['slug']}/digest.md) | {src_label} |")
    if entries:
        latest = max(entries, key=lambda e: e.get('generated_at', ''))
        lines += ['', '## 最新入库预览', '']
        lframes = sorted(os.listdir(os.path.join(repo, latest['slug'], 'frames')))
        pick = [lframes[0], lframes[len(lframes)//2], lframes[-1]] if len(lframes) >= 3 else lframes
        for fn in pick:
            lines.append(f"![{latest['slug']}]({latest['slug']}/frames/{fn})")
    with open(os.path.join(repo, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('README rebuilt,', len(entries), 'entries')
    print('DONE:', vdir)

if __name__ == '__main__':
    main()
