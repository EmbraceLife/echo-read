/* ==================== FSRS 排程器（纯前端，无依赖）====================
   公式与默认参数照 open-spaced-repetition 的参考实现（Python 包 `fsrs`，
   版本 6，21 个参数），不是我们自己发明的。

   一张卡的记忆状态只有两个数：
     S = stability     —— 现在这个记忆能"扛"多少天（越大越牢）
     D = difficulty    —— 这张卡对你有多难（1 最好记，10 最难记）
   加上 last（上次复习时刻）、state（这张卡现在在哪个阶段）。

   什么时候复习：不是"上次间隔 × 一个乘数"，而是反解——
   让"到那一天你还记得的概率"正好等于目标留存率（默认 90%）。
   公式：R(t) = (1 + FACTOR·t/S)^DECAY，令 R = 目标 → 解出 t。

   四个评分 1–4 对应 Anki 的 Again / Hard / Good / Easy。
   单元：S、间隔都用「天」，due/last 用毫秒时间戳。

   已知简化（写在这里，免得以后当 bug）：
   - 学习步长是 1 分钟 + 10 分钟两步（照 Anki 默认 "1m 10m"）；新卡按「记住」跳步直接毕业，
     跟 Anki 里 Easy 的行为一致。
   - fuzz（Anki 默认给间隔加 5%~15% 随机扰动）默认关掉，便于核对数据；
     要开就把 FUZZ 改成 true。
   - 同一天内重复复习走 short-term 公式，跟参考实现一致。 */
(function () {
  'use strict';

  /* FSRS-6 默认参数（和 Python 包 fsrs 的 DEFAULT_PARAMETERS 一字不差） */
  var W = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001,
    1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483,
    0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542
  ];
  var DECAY = -W[20];                          // -0.1542
  var FACTOR = Math.pow(0.9, 1 / DECAY) - 1;   // 0.9^(1/DECAY) - 1
  var DESIRED_RETENTION = 0.9;
  var MAX_IVL = 36500;
  var MIN_S = 0.001;
  var LEARN_STEPS = [1, 10];   // 学习步长（分钟）：1 分钟 + 10 分钟两步，照 Anki 默认的 "1m 10m"
  var LEARN_MIN = LEARN_STEPS[LEARN_STEPS.length - 1];   // 留个「最后一步」的别名，老代码还认它
  var FUZZ = false;
  var DAY = 86400000;

  function clampD(d) { return Math.min(10, Math.max(1, d)); }
  function clampS(s) { return Math.max(MIN_S, s); }
  function exp(x) { return Math.exp(x); }

  /* ---------- 基础公式 ---------- */
  function initS(rating) { return clampS(W[rating - 1]); }
  function initD(rating) { return clampD(W[4] - exp(W[5] * (rating - 1)) + 1); }

  function retrievability(S, elapsedDays) {
    if (!S) return 0;
    var t = Math.max(0, elapsedDays);
    return Math.pow(1 + FACTOR * t / S, DECAY);
  }

  function nextInterval(S) {
    var ivl = (S / FACTOR) * (Math.pow(DESIRED_RETENTION, 1 / DECAY) - 1);
    ivl = Math.round(ivl);
    return Math.min(MAX_IVL, Math.max(1, ivl));
  }

  function nextD(D, rating) {
    var delta = -(W[6] * (rating - 3));
    var damped = D + (10 - D) * delta / 9;
    var d0Easy = W[4] - exp(W[5] * 3) + 1;   // 不 clamp：参考实现这里用的是未夹紧值
    return clampD(W[7] * d0Easy + (1 - W[7]) * damped);
  }

  /* 答对（Hard/Good/Easy）后的新稳定性 */
  function recallS(D, S, R, rating) {
    var hard = rating === 2 ? W[15] : 1;
    var easy = rating === 4 ? W[16] : 1;
    return clampS(S * (1 + exp(W[8]) * (11 - D) * Math.pow(S, -W[9]) *
      (exp((1 - R) * W[10]) - 1) * hard * easy));
  }

  /* 答错（Again）后的新稳定性 */
  function forgetS(D, S, R) {
    var longTerm = W[11] * Math.pow(D, -W[12]) *
      (Math.pow(S + 1, W[13]) - 1) * exp((1 - R) * W[14]);
    var shortTerm = S / exp(W[17] * W[18]);
    return clampS(Math.min(longTerm, shortTerm));
  }

  /* 同一天内再答：稳定性按分钟级公式微调（不跳天） */
  function shortTermS(S, rating) {
    var inc = exp(W[17] * (rating - 3 + W[18])) * Math.pow(S, -W[19]);
    if (rating >= 2) inc = Math.max(inc, 1);
    return clampS(S * inc);
  }

  function fuzzDays(ivlDays) {
    if (!FUZZ) return ivlDays;
    var f = ivlDays >= 20 ? 0.05 : (ivlDays >= 7 ? 0.1 : (ivlDays >= 2.5 ? 0.15 : 0));
    if (!f) return ivlDays;
    var lo = Math.max(2, Math.round(ivlDays * (1 - f)));
    var hi = Math.min(MAX_IVL, Math.round(ivlDays * (1 + f)));
    return lo >= hi ? ivlDays : lo + Math.floor(Math.random() * (hi - lo + 1));
  }

  /* ---------- 一张新卡出生 ---------- */
  function newCard() {
    return { state: 'new', S: 0, D: 0, ivl: 0, due: 0, reps: 0, lapses: 0, last: 0, step: 0 };
  }

  /* ---------- 核心：评一次分，算出下一张什么时候见 ----------
     card：{state,S,D,ivl,due,reps,lapses,last}
     rating：1 Again / 2 Hard / 3 Good / 4 Easy
     now：毫秒时间戳
     返回新的 card（不改传进来的那个） */
  function review(card, rating, now) {
    var c = {
      state: card.state || 'new', S: card.S || 0, D: card.D || 0,
      ivl: card.ivl || 0, due: card.due || 0,
      reps: card.reps || 0, lapses: card.lapses || 0, last: card.last || 0,
      step: card.step || 0,          // 现在走到学习步的第几步（0 = 第一步 1 分钟）
    };
    now = now || Date.now();
    c.reps++;
    if (rating === 1) c.lapses++;

    var elapsedDays = c.last ? Math.floor((now - c.last) / DAY) : null;

    /* 1) 第一次见这张卡（或从没算过 S/D） */
    if (c.state === 'new' || !c.S) {
      c.S = initS(rating);
      c.D = initD(rating);
      c.step = 0;
      if (rating === 4) {
        c.state = 'review';                       // 新卡按「记住」= Easy：跳过学习步直接毕业
        c.ivl = nextInterval(c.S);
        c.due = now + fuzzDays(c.ivl) * DAY;
      } else if (rating === 1) {
        c.state = 'learning';                     // 忘了：回第一步（1 分钟）
        c.ivl = 0;
        c.due = now + LEARN_STEPS[0] * 60000;
      } else if (rating === 2) {
        c.state = 'learning';                     // 生疏：留在第一步，1.5 倍时长
        c.ivl = 0;
        c.due = now + LEARN_STEPS[0] * 1.5 * 60000;
      } else {
        c.state = 'learning';                     // 眼熟：进第二步（默认 10 分钟），还没毕业
        c.step = Math.min(1, LEARN_STEPS.length - 1);
        c.ivl = 0;
        c.due = now + LEARN_STEPS[c.step] * 60000;
      }
      c.last = now;
      return c;
    }

    /* 2) 学习 / 重学阶段：分钟级，一步步走完才毕业 */
    if (c.state === 'learning' || c.state === 'relearn') {
      if (elapsedDays === null || elapsedDays < 1) {
        c.S = shortTermS(c.S, rating);
        c.D = nextD(c.D, rating);
      } else {
        c.S = rating === 1 ? forgetS(c.D, c.S, retrievability(c.S, elapsedDays))
                           : recallS(c.D, c.S, retrievability(c.S, elapsedDays), rating);
        c.D = nextD(c.D, rating);
      }
      var step = c.step || 0;
      if (rating === 1) {
        c.step = 0;                                // 忘了：退回第一步
        c.ivl = 0;
        c.due = now + LEARN_STEPS[0] * 60000;
      } else if (rating === 2) {
        c.ivl = 0;                                 // 生疏：留在这一步，1.5 倍时长
        c.due = now + LEARN_STEPS[Math.min(step, LEARN_STEPS.length - 1)] * 1.5 * 60000;
      } else if (rating === 4 || step >= LEARN_STEPS.length - 1) {
        c.state = 'review';                        // 走完最后一步（或直接按「记住」）→ 毕业
        c.step = 0;
        c.ivl = nextInterval(c.S);
        c.due = now + fuzzDays(c.ivl) * DAY;
      } else {
        c.step = step + 1;                         // 眼熟：进下一步
        c.ivl = 0;
        c.due = now + LEARN_STEPS[c.step] * 60000;
      }
      c.last = now;
      return c;
    }

    /* 3) 正常复习阶段：天级 */
    var R = retrievability(c.S, elapsedDays === null ? 0 : elapsedDays);
    if (elapsedDays !== null && elapsedDays < 1) {
      c.S = shortTermS(c.S, rating);                // 同一天又刷了一遍
    } else {
      c.S = rating === 1 ? forgetS(c.D, c.S, R) : recallS(c.D, c.S, R, rating);
    }
    c.D = nextD(c.D, rating);

    if (rating === 1) {
      c.state = 'relearn';
      c.step = 0;                                  // 复习卡忘了：退回第一步重学
      c.ivl = 0;
      c.due = now + LEARN_STEPS[0] * 60000;
    } else {
      c.state = 'review';
      c.ivl = nextInterval(c.S);
      c.due = now + fuzzDays(c.ivl) * DAY;
    }
    c.last = now;
    return c;
  }

  /* ---------- 从 SM-2 的旧卡迁移 ----------
     旧卡有 ivl / ease / reps：间隔 ivl 本来是按"约 90% 留存"排的，
     所以 S 直接取 ivl 就对；难度用 ease 折算（ease 越高越简单）。
     旧卡一迁移就带着历史，不用从零开始。 */
  function fromLegacy(old) {
    if (!old) return newCard();
    if (old.state && old.S) return old;             // 已经是 FSRS 卡
    var c = newCard();
    c.reps = old.reps || 0;
    c.lapses = old.lapses || 0;
    c.due = old.due || Date.now();
    c.ivl = old.ivl || 0;
    c.last = old.last || (c.ivl ? Date.now() - c.ivl * DAY : 0);   // 旧卡默认"今天刚到期"

    if (!c.reps || !c.ivl) {
      c.state = c.reps ? 'relearn' : 'new';
      c.S = c.reps ? initS(3) : 0;
      c.D = c.reps ? initD(3) : 0;
      if (c.reps && !c.due) c.due = Date.now();
      return c;
    }
    c.state = 'review';
    c.S = clampS(c.ivl);
    c.D = clampD(15 - 4 * (old.ease == null ? 2.5 : old.ease));
    return c;
  }

  /* 换成自己数据训练出来的参数（Anki 里那个 Optimize 按钮干的事）。
     长度必须是 21 个有限数字；换完之后 DECAY / FACTOR 跟着重算，
     因为"几天后到期"这条曲线就是靠这三个数解出来的，只换 W 不换它们等于没换。 */
  function setW(arr) {
    if (!Array.isArray(arr) || arr.length !== 21) return false;
    for (var i = 0; i < arr.length; i++) {
      if (typeof arr[i] !== 'number' || !isFinite(arr[i])) return false;
    }
    W = arr.slice();
    DECAY = -W[20];
    FACTOR = Math.pow(0.9, 1 / DECAY) - 1;
    var lib = (typeof window !== 'undefined') ? window.FSRS : null;
    if (lib) { lib.W = W.slice(); lib.DECAY = DECAY; lib.FACTOR = FACTOR; }
    return true;
  }

  var G = (typeof window !== 'undefined') ? window : globalThis;
  G.FSRS = {
    W: W.slice(),
    DECAY: DECAY, FACTOR: FACTOR, DESIRED_RETENTION: DESIRED_RETENTION,
    LEARN_MIN: LEARN_MIN, LEARN_STEPS: LEARN_STEPS.slice(),
    newCard: newCard, review: review, fromLegacy: fromLegacy,
    retrievability: retrievability, nextInterval: nextInterval, setW: setW,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = G.FSRS;
})();
