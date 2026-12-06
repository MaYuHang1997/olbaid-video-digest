# -*- coding: utf-8 -*-
"""B站入栈命令：一条B站链接 -> curl可达公开内容(简介/评论/标签/数据/弹幕/字幕) + digest payload 打包入栈
用法: python 入库视频.py <B站链接> [--slug 名称] [--repo 仓库根] [--no-push]
幂等：frames 非空跳过抽帧；digest.md 存在跳过生成；bili.json/meta/README 每次重建。
入栈后自动 git add/commit/push（SSH 通道），--no-push 可关。
"""
import base64, hashlib, json, os, re, subprocess, sys, time, urllib.request, zlib

BASE = r'D:\Documents\qwen-agent\mnBD53Auzt\default'
FF = os.path.join(BASE, 'ffmpeg', 'ffmpeg.exe')
FFP = os.path.join(BASE, 'ffmpeg', 'ffprobe.exe')
PY = sys.executable
REPO = os.path.dirname(os.path.abspath(__file__))
SERVER = 'http://127.0.0.1:8082'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
      'Referer': 'https://www.bilibili.com/'}

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', **kw)

def jget(url):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25)
        return json.load(r)
    except Exception as e:
        return {'code': -1, 'message': str(e)[:150]}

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

def fetch_bili(bvid):
    """curl 可达的B站公开内容；不可达的记 null 不伪造"""
    out = {'bvid': bvid, 'fetched_at': time.strftime('%Y-%m-%dT%H:%M:%S+08:00')}
    view = jget(f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}')
    d = view.get('data') or {}
    out['view_code'] = view.get('code')
    out['title'] = d.get('title')
    out['desc'] = d.get('desc')
    out['owner'] = d.get('owner')
    out['stat'] = d.get('stat')
    out['pubdate'] = d.get('pubdate')
    out['tname'] = d.get('tname')
    out['pages'] = [{'cid': p.get('cid'), 'part': p.get('part'), 'duration': p.get('duration')}
                    for p in (d.get('pages') or [])]
    aid, cid = d.get('aid'), d.get('cid')
    tags = jget(f'https://api.bilibili.com/x/tag/archive/tags?bvid={bvid}')
    out['tags'] = [t.get('tag_name') for t in (tags.get('data') or [])] if tags.get('code') == 0 else None
    # 评论：旧接口免登录可达，逐页抓热评（上限5页），记总数与实抓数
    replies, pn, total = [], 1, (d.get('stat') or {}).get('reply')
    while pn <= 5:
        rp = jget(f'https://api.bilibili.com/x/v2/reply?type=1&oid={aid}&sort=2&pn={pn}&ps=20')
        if rp.get('code') != 0:
            break
        rs = (rp.get('data') or {}).get('replies') or []
        if not rs:
            break
        for r in rs:
            replies.append({'uname': (r.get('member') or {}).get('uname'),
                            'like': r.get('like'), 'ctime': r.get('ctime'),
                            'message': (r.get('content') or {}).get('message')})
        pn += 1
        time.sleep(0.4)
    out['comments'] = {'total': total, 'fetched': len(replies), 'sort': 'hot', 'items': replies}
    # 弹幕：list.so 为 deflate 压缩 XML
    out['danmaku'] = None
    try:
        raw = urllib.request.urlopen(urllib.request.Request(
            f'https://api.bilibili.com/x/v1/dm/list.so?oid={cid}', headers=UA), timeout=25).read()
        xml = zlib.decompress(raw, -15).decode('utf-8', 'replace')
        dms = re.findall(r'<d p="([^"]+)">([^<]*)</d>', xml)
        out['danmaku'] = {'fetched': len(dms),
                          'items': [{'p': p, 'text': t} for p, t in dms[:500]]}
    except Exception:
        pass
    # 字幕：有则抓 JSON，无则 null
    out['subtitles'] = None
    pl = jget(f'https://api.bilibili.com/x/player/v2?bvid={bvid}&cid={cid}')
    subs = ((pl.get('data') or {}).get('subtitle') or {}).get('subtitles') or []
    if subs:
        got = []
        for s in subs[:2]:
            u = s.get('subtitle_url') or ''
            if u.startswith('//'):
                u = 'https:' + u
            sj = jget(u)
            got.append({'lan': s.get('lan'), 'body': sj.get('body')})
        out['subtitles'] = got
    return out

def ask_video(video_bytes_b64, prompt, fps, max_tokens=4000, effort='low'):
    # 分镜为感知转述任务：低思考档防 reasoning 耗尽 max_tokens 致空正文
    body = {"model": "qwen4", "messages": [{"role": "user", "content": [
        {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + video_bytes_b64}},
        {"type": "text", "text": prompt}]}],
        "max_tokens": max_tokens, "stream": False, "mm_processor_kwargs": {"fps": fps},
        "chat_template_kwargs": {"reasoning_effort": effort}}
    req = urllib.request.Request(SERVER + '/v1/chat/completions',
        data=json.dumps(body).encode('utf-8'), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=900) as r:
        res = json.load(r)
    return res['choices'][0]['message']['content']

FULL_PROMPT = (
    '你是视频分镜员。请把这个视频嚼碎，输出 Markdown，包含：\n'
    '## 一句话摘要\n## 角色与场景\n## 分镜（按时间顺序，每条格式：`[起-止秒] 画面描述`，尽量给准确秒数）\n'
    '## 烧录字幕（画面里出现的文字，逐条带出现秒数；没有就写"无"）\n'
    '## 氛围与风格\n只输出 Markdown，不要多余解释。'
)

def gen_digest(video, dur, fps):
    """短视频单遍；长视频按4分钟分段各自生成再合并，防输出截断"""
    if dur <= 260:
        with open(video, 'rb') as f:
            return ask_video(base64.b64encode(f.read()).decode(), FULL_PROMPT, fps)
    seg = 240
    n = int((dur + seg - 1) // seg)
    parts, summaries = [], []
    for i in range(n):
        st = i * seg
        en = min(dur, st + seg)
        clip = os.path.join(BASE, 'video-tools', 'downloads', f'_seg{i}.mp4')
        r = run([FF, '-y', '-v', 'error', '-ss', str(st), '-to', str(en), '-i', video,
                 '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '28', '-an', clip])
        if r.returncode != 0:
            print('SEG CUT FAIL', i, r.stderr[-200:]); continue
        with open(clip, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode()
        segprompt = (
            f'你是视频分镜员。这是原视频第 {st:.0f}-{en:.0f} 秒的片段（片段内时间从0开始）。\n'
            f'请输出 Markdown：\n## 片段摘要（一句话）\n'
            f'## 分镜（按时间顺序，每条格式：`[起-止秒] 画面描述`，秒数用**原视频绝对时间**=片段内时间+{st:.0f}）\n'
            f'## 烧录字幕（画面文字，带绝对秒数；没有写"无"）\n只输出 Markdown。'
        )
        t0 = time.time()
        txt = ask_video(b64, segprompt, fps)
        for retry in range(2):
            if txt and txt.strip():
                break
            print(f'seg {i} EMPTY, retry {retry+1}')
            time.sleep(3)
            txt = ask_video(b64, segprompt, fps)
        if not (txt and txt.strip()):
            print(f'seg {i} STILL EMPTY AFTER RETRIES'); sys.exit(3)
        print(f'seg {i} [{st:.0f}-{en:.0f}s] done in {time.time()-t0:.0f}s, {len(txt)} chars')
        parts.append(f'<!-- seg {i}: {st:.0f}-{en:.0f}s -->\n' + txt)
        m = re.search(r'#{1,3}\s*片段摘要\s*\n+\s*(.+)', txt)
        if m:
            summaries.append(f'[{st:.0f}-{en:.0f}s] ' + m.group(1).strip())
        else:
            first = next((l.strip() for l in txt.splitlines()
                          if l.strip() and not l.strip().startswith('#')), '')
            if first:
                summaries.append(f'[{st:.0f}-{en:.0f}s] ' + first[:120])
        os.remove(clip)
    head = ('## 一句话摘要\n' + '；'.join(summaries) + '\n\n'
            '## 分镜（全片，按时间顺序，绝对秒数）\n\n')
    return head + '\n\n'.join(parts)

def main():
    args = list(sys.argv[1:])
    slug = None; repo = REPO; push = True
    if '--slug' in args:
        i = args.index('--slug'); slug = args[i+1]; del args[i:i+2]
    if '--repo' in args:
        i = args.index('--repo'); repo = args[i+1]; del args[i:i+2]
    if '--no-push' in args:
        push = False; args.remove('--no-push')
    src = args[0]
    m = re.search(r'(BV[0-9A-Za-z]+)', src)
    if not m:
        print('ONLY BILIBILI LINKS ACCEPTED (BV...):', src); sys.exit(1)
    bvid = m.group(1)
    source_url = f'https://www.bilibili.com/video/{bvid}'

    bili = fetch_bili(bvid)
    print('bili fetched: title=', bili.get('title'), 'comments=', bili['comments']['fetched'],
          'danmaku=', (bili.get('danmaku') or {}).get('fetched'))

    dl = os.path.join(BASE, 'video-tools', '下载B站.py')
    r = run([PY, dl, source_url, os.path.join(BASE, 'video-tools', 'downloads')])
    if r.returncode != 0:
        print('DOWNLOAD FAIL:', r.stdout[-300:], r.stderr[-300:]); sys.exit(1)
    video = r.stdout.strip().splitlines()[-1]

    if not slug:
        slug = bvid
    vdir = os.path.join(repo, slug)
    fdir = os.path.join(vdir, 'frames')
    os.makedirs(fdir, exist_ok=True)
    with open(os.path.join(vdir, 'bili.json'), 'w', encoding='utf-8') as f:
        json.dump(bili, f, ensure_ascii=False, indent=2)

    dur, w, h = probe(video)
    fps = round(min(2.0, max(0.1, 40.0 / dur)), 2)
    print(f'slug={slug} dur={dur:.1f}s {w}x{h} fps={fps}')

    if not any(f.endswith('.jpg') for f in os.listdir(fdir)):
        r = run([FF, '-y', '-v', 'error', '-i', video, '-vf', f'fps={fps}', '-q:v', '2',
                 os.path.join(fdir, 'f%03d.jpg')])
        if r.returncode != 0:
            print('FFMPEG FAIL:', r.stderr[-300:]); sys.exit(1)
    frames = sorted(f for f in os.listdir(fdir) if f.endswith('.jpg'))
    print('frames:', len(frames))

    dpath = os.path.join(vdir, 'digest.md')
    if not os.path.exists(dpath):
        if not health():
            print('SERVER 8082 DOWN — 先启动 Qwen4 服务再跑'); sys.exit(2)
        t0 = time.time()
        content = gen_digest(video, dur, fps)
        head = [f"> **原片**：{bili.get('title')}",
                f"> **UP主/版权方**：{(bili.get('owner') or {}).get('name')}（B站 UID {(bili.get('owner') or {}).get('mid')}）",
                f"> **来源**：{source_url}",
                '> **AI 生成内容**：以下分镜由 Qwen4-35B-A3B 转述，时间戳为估计值；版权归原作者/版权方所有，详见 [COPYRIGHT.md](../COPYRIGHT.md)']
        content = '\n'.join(head) + '\n\n' + content
        with open(dpath, 'w', encoding='utf-8') as f:
            f.write(content)
        print(f'digest generated in {time.time()-t0:.0f}s')
    else:
        print('digest exists, skip')

    sha = hashlib.sha256()
    with open(video, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            sha.update(chunk)
    meta = {
        'slug': slug, 'bvid': bvid, 'source_url': source_url,
        'source_sha256': sha.hexdigest().upper(), 'duration_sec': round(dur, 2),
        'width': w, 'height': h, 'fps_extract': fps, 'frames': len(frames),
        'bili_title': bili.get('title'), 'bili_uploader': (bili.get('owner') or {}).get('name'),
        'bili_uploader_id': (bili.get('owner') or {}).get('mid'),
        'comments_total': bili['comments']['total'], 'comments_fetched': bili['comments']['fetched'],
        'danmaku_fetched': (bili.get('danmaku') or {}).get('fetched'),
        'has_subtitles': bool(bili.get('subtitles')),
        'model': 'Qwen4-35B-A3B (UD-IQ4_XS, ROCm10+MTP, local llama.cpp b13002)',
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S+08:00'),
        'note': 'digest 为有损转述,时间戳为模型估计;关键帧稀疏采样;评论/弹幕为免登录接口实抓子集,非全量',
    }
    with open(os.path.join(vdir, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # README 索引（重建）
    entries = []
    for name in sorted(os.listdir(repo)):
        mp = os.path.join(repo, name, 'meta.json')
        if os.path.isfile(mp):
            with open(mp, encoding='utf-8') as f:
                entries.append(json.load(f))
    lines = [
        '# B站入栈档案 (Bili Stack Archive)', '',
        '每条B站链接一次入栈：**curl 可达的公开内容（简介/评论/标签/数据/弹幕/字幕）+ 关键帧 + AI 分镜 digest** 打包成一个子文件夹。',
        '没有原生视频通道的助理/朋友，读图文即可参与讨论。', '',
        '- 消费协议（给 AI 助理）：[FOR_AGENTS.md](FOR_AGENTS.md)',
        '- 版权与来源声明：[COPYRIGHT.md](COPYRIGHT.md)',
        '- 入栈命令：`python 入库视频.py <B站链接>`（自动抓取+digest+提交推送）',
        '- ⚠️ 有损声明：分镜为模型转述、时间戳为估计值；关键帧稀疏采样；评论/弹幕为免登录接口实抓子集（meta 记总数与实抓数）', '',
        '## 索引', '',
        '| 入栈 | 标题 | UP主/版权方 | 时长 | 帧 | 评论(抓/总) | 分镜 | 来源 |',
        '|---|---|---|---|---|---|---|---|',
    ]
    for e in entries:
        title = e.get('bili_title') or e['slug']
        up = e.get('bili_uploader') or '（未署名）'
        cm = f"{e.get('comments_fetched', '?')}/{e.get('comments_total', '?')}"
        lines.append(f"| {e['slug']} | {title} | {up} | {e['duration_sec']}s | {e['frames']} | {cm} | [digest]({e['slug']}/digest.md) | [链接]({e['source_url']}) |")
    if entries:
        latest = max(entries, key=lambda e: e.get('generated_at', ''))
        lines += ['', '## 最新入栈预览', '']
        lframes = sorted(os.listdir(os.path.join(repo, latest['slug'], 'frames')))
        pick = [lframes[0], lframes[len(lframes)//2], lframes[-1]] if len(lframes) >= 3 else lframes
        rr = run(['git', 'remote', 'get-url', 'origin'], cwd=repo).stdout.strip()
        mm = re.search(r'github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$', rr)
        ghpath = mm.group(1) if mm else 'MaYuHang1997/olbaid-video-digest'
        for fn in pick:
            # raw.githubusercontent 在国内常被墙；jsDelivr CDN 镜像实测可达
            lines.append(f"![{latest['slug']}](https://cdn.jsdelivr.net/gh/{ghpath}@main/{latest['slug']}/frames/{fn})")
    with open(os.path.join(repo, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('README rebuilt,', len(entries), 'entries')

    if push:
        run(['git', 'add', '-A'], cwd=repo)
        c = run(['git', '-c', 'user.name=video-digest-bot', '-c', 'user.email=bot@local',
                 'commit', '-m', f'stack: {bvid} {bili.get("title") or ""}'], cwd=repo)
        if c.returncode == 0:
            p = run(['git', 'push', 'origin', 'main'], cwd=repo)
            print('PUSH:', 'OK' if p.returncode == 0 else p.stderr[-200:])
        else:
            print('COMMIT:', c.stdout[-150:], c.stderr[-150:])
    print('DONE:', vdir)

if __name__ == '__main__':
    main()
