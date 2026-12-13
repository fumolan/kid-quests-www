#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
游戏小屋 · 家庭学习服务器
静态托管 + 游戏管理 API（删除 / 遍历重建 / 回收站恢复）

网页接口（页面上「🔧 家长管理」会调用）：
  GET  /api/games    当前游戏清单（games.json）
  GET  /api/trash    回收站文件列表
  POST /api/delete   {"file": "xxx.html"}  下架：清单移除 + 文件移入 .trash/
  POST /api/rescan   遍历目录里的 *.html 重建清单（保留旧介绍，新游戏自动识别）
  POST /api/restore  {"file": "xxx.html"}  从回收站恢复

命令行（不开浏览器也能用）：
  python3 server.py [端口]                启动服务器（默认 8899）
  python3 server.py rescan [--root=目录]  遍历文件列表，重建 games.json
  python3 server.py delete 文件名.html    下架单个游戏
  python3 server.py restore 文件名.html   从回收站恢复
"""
import json
import os
import re
import shutil
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
GAMES_JSON = os.path.join(ROOT, 'games.json')
TRASH_DIR = os.path.join(ROOT, '.trash')
REPORTS_DIR = os.path.join(ROOT, '.records')
SESSIONS_FILE = os.path.join(REPORTS_DIR, 'sessions.jsonl')
PLAYERS = ('kid', 'dad', 'mom')
PLAYER_ZH = {'kid': '娃', 'dad': '爸爸', 'mom': '妈妈'}

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*\.html$')
DATE_RE = re.compile(r'(\d{4}-\d{2}-\d{2})')
TITLE_RE = re.compile(r'<title>(.*?)</title>', re.S | re.I)
DESC_RE = re.compile(r'<meta\s+name=["\']description["\']\s+content=["\'](.*?)["\']', re.I)
EMOJI_RE = re.compile('[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]')

# 遍历新文件时猜科目的关键词表（顺序即优先级）
SUBJECT_RULES = [
    (('拼音', 'pinyin'), '语文·拼音'),
    (('识字', '汉字', 'hanzi'), '识字阅读'),
    (('键盘', '打字', 'typing'), '字母/键盘'),
    (('规律', '推理', '思维', 'logic'), '思维·推理'),
    (('常识', '生活', 'knowledge'), '常识·生活'),
    (('数学', '数数', '加法', 'math'), '数学思维'),
    (('字母', '英语', '单词', 'animal', 'abc', 'english', 'word', 'spelling', 'letter'), '英语听力'),
]


def guess_subject(text):
    t = text.lower()
    for keywords, subject in SUBJECT_RULES:
        for kw in keywords:
            if kw in t:
                return subject
    return '综合·待分类'


def load_games():
    try:
        with open(GAMES_JSON, encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data.get('games'), list):
            return data
    except (OSError, ValueError):
        pass
    return {'updated': '', 'games': []}


def save_games(data):
    data['updated'] = time.strftime('%Y-%m-%d %H:%M')
    data['games'] = [g for g in data['games'] if isinstance(g, dict) and g.get('file')]
    tmp = GAMES_JSON + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(tmp, GAMES_JSON)


def scan_entry(fname):
    """遍历文件列表：从单个游戏 html 里提取 标题/图标/科目/日期 等信息"""
    path = os.path.join(ROOT, fname)
    info = {
        'file': fname,
        'title': '',
        'emoji': '🎮',
        'subject': '',
        'date': '',
        'desc': '（扫描收录，简介待补充）',
        'status': 'untested',
    }
    m = DATE_RE.search(fname)
    if m:
        info['date'] = m.group(1)
    else:
        try:
            info['date'] = time.strftime('%Y-%m-%d', time.localtime(os.path.getmtime(path)))
        except OSError:
            info['date'] = time.strftime('%Y-%m-%d')

    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            text = f.read()
        mt = TITLE_RE.search(text)
        if mt:
            info['title'] = re.sub(r'\s+', ' ', mt.group(1)).strip()
        md = DESC_RE.search(text)
        if md and md.group(1).strip():
            info['desc'] = md.group(1).strip()
        em = EMOJI_RE.search(text[:4000]) or EMOJI_RE.search(text)
        if em:
            info['emoji'] = em.group(0)
    except OSError:
        pass

    if not info['title']:
        info['title'] = os.path.splitext(fname)[0]
    info['subject'] = guess_subject(fname + ' ' + info['title'])
    return info


def rescan():
    """遍历 ROOT 下所有游戏 html：旧条目保序保留介绍，新文件追加并自动识别"""
    old = load_games()
    old_map = {}
    for g in old['games']:
        f = g.get('file')
        if isinstance(f, str) and NAME_RE.match(f):
            old_map[f] = g

    disk = sorted(
        f for f in os.listdir(ROOT)
        if f != 'index.html' and NAME_RE.match(f)
        and os.path.isfile(os.path.join(ROOT, f))
    )

    games, seen = [], set()
    for f, old_entry in old_map.items():
        if f in disk:
            entry = dict(old_entry)
            for k, v in scan_entry(f).items():
                if not entry.get(k):
                    entry[k] = v
            games.append(entry)
            seen.add(f)
    for f in disk:
        if f not in seen:
            games.append(scan_entry(f))

    data = {'updated': time.strftime('%Y-%m-%d %H:%M'), 'games': games}
    save_games(data)
    return data


def _check_name(fname):
    if not isinstance(fname, str) or not NAME_RE.match(fname) or fname == 'index.html':
        raise ValueError('不认识的文件名: %r' % (fname,))


def delete_game(fname, to_trash=True):
    """下架一个游戏：从清单移除，文件移入 .trash/（可恢复）"""
    _check_name(fname)
    data = load_games()
    before = len(data['games'])
    data['games'] = [g for g in data['games'] if g.get('file') != fname]
    src = os.path.join(ROOT, fname)
    if os.path.isfile(src) and to_trash:
        os.makedirs(TRASH_DIR, exist_ok=True)
        dst = os.path.join(TRASH_DIR, fname)
        if os.path.exists(dst):
            dst = os.path.join(TRASH_DIR, '%s.%s.bak.html' % (os.path.splitext(fname)[0], time.strftime('%H%M%S')))
        shutil.move(src, dst)
    save_games(data)
    return data, before - len(data['games'])


def restore_game(fname):
    """从回收站恢复一个游戏，并重新扫描收录"""
    _check_name(fname)
    src = os.path.join(TRASH_DIR, fname)
    if not os.path.isfile(src):
        raise ValueError('回收站里没有这个文件: %s' % fname)
    shutil.move(src, os.path.join(ROOT, fname))
    return rescan()


def trash_files():
    if not os.path.isdir(TRASH_DIR):
        return []
    return sorted(f for f in os.listdir(TRASH_DIR) if NAME_RE.match(f))


def prune_missing():
    """启动时清理：清单里指向已不存在文件的条目"""
    data = load_games()
    kept, gone = [], []
    for g in data['games']:
        f = g.get('file', '')
        if os.path.isfile(os.path.join(ROOT, f)):
            kept.append(g)
        else:
            gone.append(g)
    if gone:
        data['games'] = kept
        save_games(data)
    return [g.get('file') for g in gone]


def _num(value, lo=0, hi=999):
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, n))


def append_report(payload):
    """记录一局游戏表现（页面里的 reporter.js 自动上报），一行一条。"""
    now = time.localtime()
    player = payload.get('player')
    record = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S', now),
        'day': time.strftime('%Y-%m-%d', now),
        'player': player if player in PLAYERS else 'kid',
        'game': str(payload.get('game', ''))[:120],
        'title': str(payload.get('title', ''))[:80],
        'seconds': _num(payload.get('seconds'), 0, 14400),
        'maxLevel': _num(payload.get('maxLevel')),
        'totalLevels': _num(payload.get('totalLevels')),
        'finished': bool(payload.get('finished')),
        'stars': _num(payload.get('stars')),
    }
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(SESSIONS_FILE, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')
    return record


def read_reports():
    if not os.path.isfile(SESSIONS_FILE):
        return []
    out = []
    try:
        with open(SESSIONS_FILE, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def build_profile(player='kid'):
    """把上报记录聚合成某位玩家的能力画像：各科目上限、喜好排行、挑战建议。"""
    player = player if player in PLAYERS else 'kid'
    games = {g.get('file'): g for g in load_games().get('games', [])}
    records = [r for r in read_reports() if r.get('player', 'kid') == player]
    profile = {
        'player': player,
        'playerName': PLAYER_ZH[player],
        'days': len({r.get('day') for r in records}),
        'sessions': len(records),
        'minutes': round(sum(r.get('seconds', 0) for r in records) / 60.0, 1),
        'subjects': [],
        'likes': [],
        'suggestion': None,
    }
    if not records:
        return profile

    by_game = {}
    for r in records:
        by_game.setdefault(r.get('game', ''), []).append(r)

    game_stats, subject_stats = [], {}
    for fname, rows in by_game.items():
        meta = games.get(fname, {})
        subject = meta.get('subject', '其他')
        levels = [r.get('maxLevel', 0) for r in rows if r.get('maxLevel')]
        best = max(levels) if levels else 0
        total = max([r.get('totalLevels', 0) for r in rows] + [0])
        minutes = round(sum(r.get('seconds', 0) for r in rows) / 60.0, 1)
        half = len(levels) // 2
        stalled = bool(levels) and len(levels) >= 2 and max(levels[half:] or [0]) <= max(levels[:half] or [0])
        stat = {
            'game': fname,
            'title': meta.get('title', fname),
            'subject': subject,
            'sessions': len(rows),
            'minutes': minutes,
            'finished': sum(1 for r in rows if r.get('finished')),
            'bestLevel': best,
            'totalLevels': total,
            'ratio': round(best / total, 2) if total else 0,
            'stalled': stalled,
            'lastDay': rows[-1].get('day', ''),
        }
        game_stats.append(stat)

        s = subject_stats.setdefault(subject, {
            'subject': subject, 'sessions': 0, 'minutes': 0.0,
            'ratio': 0, 'stalled': False, 'ceiling': 0,
            'totalLevels': 0, 'topGame': stat['title'], 'topGameFile': fname, 'topMinutes': -1.0,
        })
        s['sessions'] += stat['sessions']
        s['minutes'] = round(s['minutes'] + minutes, 1)
        if stat['ratio'] >= s['ratio'] and stat['ratio'] > 0:
            s['ratio'] = stat['ratio']
            s['ceiling'] = best
            s['totalLevels'] = total
        s['stalled'] = s['stalled'] or stalled
        if minutes > s['topMinutes']:
            s['topMinutes'] = minutes
            s['topGame'] = stat['title']
            s['topGameFile'] = fname

    for s in subject_stats.values():
        s.pop('topMinutes', None)
    profile['subjects'] = sorted(subject_stats.values(), key=lambda s: s['minutes'], reverse=True)

    profile['likes'] = [
        {'title': g['title'], 'subject': g['subject'], 'minutes': g['minutes'], 'sessions': g['sessions']}
        for g in sorted(game_stats, key=lambda g: g['minutes'] + g['sessions'] * 1.5, reverse=True)[:3]
    ]

    candidates = [s for s in profile['subjects'] if s['ratio'] > 0]
    if candidates:
        top = max(candidates, key=lambda s: s['minutes'])
        mood = '最近在同一个关卡停滞，适合来一份进阶挑战' if top['stalled'] else '还有上升空间，适合巩固加一点新难度'
        text = '%s目前最爱玩%s（%.0f 分钟），上限约第 %d 关（共 %d 关）——%s：前 %d 关复习建立信心，后面每关加难 10-15%%，刚好卡在能力边缘。' % (
            PLAYER_ZH[player], top['subject'], top['minutes'], top['ceiling'], top['totalLevels'], mood,
            max(1, top['ceiling'] - 2),
        )
        profile['suggestion'] = {
            'text': text,
            'subject': top['subject'],
            'game': top['topGameFile'],
            'title': top['topGame'],
            'bestLevel': top['ceiling'],
            'totalLevels': max(top['totalLevels'], top['ceiling'] + 4),
        }
    else:
        profile['suggestion'] = {
            'text': '再玩几局，等采集到关卡数据后，这里会给出针对性挑战建议。',
            'subject': None, 'game': None, 'title': None, 'bestLevel': 0, 'totalLevels': 0,
        }
    return profile


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def end_headers(self):
        p = self.path.lower()
        if p.startswith('/api') or p.endswith('.html') or p.endswith('.json'):
            self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_game_html(self, file_path):
        """托管游戏页并注入 reporter.js（自动采集表现数据，游戏文件本身不用改）。"""
        try:
            with open(file_path, 'rb') as f:
                html = f.read().decode('utf-8', 'ignore')
        except OSError:
            return super().do_GET()
        tag = '<script src="/reporter.js" defer></script>'
        idx = html.lower().rfind('</body>')
        html = (html[:idx] + tag + html[idx:]) if idx >= 0 else (html + tag)
        body = html.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n > 0 else b''
        if not raw:
            return {}
        return json.loads(raw.decode('utf-8'))

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/api/games':
            return self.send_json(load_games())
        if path == '/api/trash':
            return self.send_json({'files': trash_files()})
        if path == '/api/profile':
            query = parse_qs(urlparse(self.path).query)
            player = query.get('player', ['kid'])[0]
            return self.send_json(build_profile(player))
        name = os.path.basename(unquote(path))
        if path.endswith('.html') and name != 'index.html' and NAME_RE.match(name):
            file_path = os.path.join(ROOT, name)
            if os.path.isfile(file_path):
                return self.send_game_html(file_path)
        return super().do_GET()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self.read_body()
            if path == '/api/delete':
                data, n = delete_game(body.get('file', ''))
                return self.send_json({'ok': True, 'removed': n, 'data': data})
            if path == '/api/report':
                return self.send_json({'ok': True, 'record': append_report(body)})
            if path == '/api/rescan':
                return self.send_json({'ok': True, 'data': rescan()})
            if path == '/api/restore':
                return self.send_json({'ok': True, 'data': restore_game(body.get('file', ''))})
            self.send_json({'ok': False, 'error': '未知接口 ' + path}, 404)
        except ValueError as e:
            self.send_json({'ok': False, 'error': str(e)}, 400)
        except json.JSONDecodeError:
            self.send_json({'ok': False, 'error': '请求体不是合法 JSON'}, 400)

    def log_message(self, fmt, *args):
        sys.stdout.write('📝 %s\n' % (fmt % args))
        sys.stdout.flush()


def main():
    global ROOT, GAMES_JSON, TRASH_DIR
    args = list(sys.argv[1:])
    for a in list(args):
        if a.startswith('--root='):
            root = os.path.abspath(os.path.expanduser(a.split('=', 1)[1]))
            ROOT = root
            GAMES_JSON = os.path.join(ROOT, 'games.json')
            TRASH_DIR = os.path.join(ROOT, '.trash')
            args.remove(a)

    cmd = args[0] if args else 'serve'

    if cmd == 'rescan':
        data = rescan()
        print('✅ 已遍历文件列表并重建：%s（共 %d 个游戏）' % (GAMES_JSON, len(data['games'])))
        for g in data['games']:
            print('   %s %s  ← %s' % (g.get('emoji'), g.get('title'), g['file']))
        return
    if cmd == 'delete':
        if len(args) < 2:
            print('用法: python3 server.py delete 文件名.html')
            sys.exit(2)
        delete_game(args[1])
        print('🗑️ 已下架 %s（文件在 .trash/ 里，可 restore 恢复）' % args[1])
        return
    if cmd == 'restore':
        if len(args) < 2:
            print('用法: python3 server.py restore 文件名.html')
            sys.exit(2)
        data = restore_game(args[1])
        print('♻️ 已恢复 %s，清单现共 %d 个游戏' % (args[1], len(data['games'])))
        return

    port = int(cmd) if cmd.isdigit() else 8899
    for f in prune_missing():
        print('🧹 清单里移除了不存在的文件：%s' % f)
    srv = ThreadingHTTPServer(('0.0.0.0', port), Handler)
    print('🎮 游戏小屋服务器已启动: http://127.0.0.1:%d/  （管理接口 /api/games /api/delete /api/rescan /api/trash /api/restore）' % port)
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
