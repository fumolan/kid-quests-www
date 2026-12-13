/* 游戏小屋 · 表现采集脚本
 * 由 server.py 自动注入到每个游戏页（游戏文件本身零改动）。
 * 采集：可见活跃时长、最高关卡（.round-tag「第 X 关 / 共 Y 关」）、
 * 是否通关（.end-msg 结束画面出现）、星星数（.stars-line ⭐）。
 * 上报：POST /api/report，页面隐藏/关闭时补发，游玩中每 60 秒心跳。
 */
(function () {
  if (window.__gqReporter) return;
  window.__gqReporter = true;

  var file = (location.pathname.split('/').pop() || 'unknown');
  var player = 'kid';
  try { player = localStorage.getItem('gq-player') || 'kid'; } catch (e) { /* 无 localStorage：按娃处理 */ }
  var active = 0;            // 可见状态的秒数
  var lastTick = Date.now();
  var maxLevel = 0;
  var totalLevels = 0;
  var stars = 0;
  var finished = false;
  var lastSent = 0;

  function tick() {
    if (!document.hidden) active += (Date.now() - lastTick) / 1000;
    lastTick = Date.now();
  }
  setInterval(tick, 1000);

  function parseRounds() {
    var el = document.getElementById('roundTag') || document.querySelector('.round-tag');
    if (!el) return;
    var m = (el.textContent || '').match(/第\s*(\d+)\s*关(?:\s*\/\s*共\s*(\d+)\s*关)?/);
    if (!m) return;
    var cur = parseInt(m[1], 10) || 0;
    if (cur > maxLevel) maxLevel = cur;
    if (m[2]) {
      var t = parseInt(m[2], 10) || 0;
      if (t > totalLevels) totalLevels = t;
    }
  }

  function parseStars() {
    var el = document.querySelector('.stars-line');
    if (!el) return;
    var n = (el.textContent.match(/⭐/g) || []).length;
    if (n > stars) stars = n;
  }

  function checkFinished() {
    if (finished) return;
    var el = document.querySelector('.end-msg, .end-emoji');
    if (el && el.offsetParent !== null) {
      finished = true;
      send(true);
    }
  }

  function startObserve() {
    parseRounds();
    if (window.MutationObserver && document.body) {
      try {
        new MutationObserver(function () { parseRounds(); checkFinished(); })
          .observe(document.body, { subtree: true, childList: true, characterData: true });
      } catch (e) { /* 老浏览器退化为轮询 */ }
    }
    setInterval(function () { parseRounds(); checkFinished(); }, 3000);
  }
  if (document.body) startObserve();
  else document.addEventListener('DOMContentLoaded', startObserve);

  function send(force) {
    var now = Date.now();
    if (!force && now - lastSent < 20000) return;
    lastSent = now;
    parseStars();
    var payload = {
      game: file,
      player: player,
      title: (document.title || '').slice(0, 80),
      seconds: Math.round(active),
      maxLevel: maxLevel,
      totalLevels: totalLevels,
      finished: finished,
      stars: stars
    };
    try {
      fetch('/api/report', {
        method: 'POST',
        keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    } catch (e) { /* 静默失败，不打扰孩子 */ }
  }

  window.addEventListener('pagehide', function () { tick(); send(true); });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) { tick(); send(false); }
  });
  setInterval(function () { if (!document.hidden) send(false); }, 60000);
})();
