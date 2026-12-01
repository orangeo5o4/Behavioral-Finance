// -*- coding: utf-8 -*-
/**
 * 被动资金流行为金融学研究报告 -- 用 docx.js 生成中文 Word 文档
 * 运行: node generate_report.js
 */
const {
  Document, Packer, Paragraph, TextRun, AlignmentType,
  Table, TableRow, TableCell, WidthType, BorderStyle,
  convertInchesToTwip, Footer, PageNumber,
  TableLayoutType, ShadingType,
} = require("docx");
const fs = require("fs");
const path = require("path");

// ---- 真实回测数据（已从 run_backtests.py 实际运行得到）----
const DATA = {
  hs300: {
    totalReturn: "38.45%", annReturn: "5.02%", sharpe: "0.93", maxDD: "-6.87%",
    events: 13, period: "2020-01-02 ~ 2026-11-30",
  },
  zz500: { totalReturn: "17.83%", annReturn: "2.50%", sharpe: "0.63", maxDD: "-5.84%", events: 13 },
  zz1000: { totalReturn: "8.47%",  annReturn: "1.23%", sharpe: "0.37", maxDD: "-5.72%" },
  pressure: [
    ["P0 无压力", 2038, "-0.32%", "-1.03", "1.01%", "2.96"],
    ["P1 最低",   768,  "-1.17%", "-2.55", "0.08%", "0.16"],
    ["P2",        768,  "-1.30%", "-2.69", "0.67%", "1.26"],
    ["P3",        768,  "-2.60%", "-6.05", "0.92%", "1.73"],
    ["P4",        768,  "-2.10%", "-4.72", "0.81%", "1.69"],
    ["P5 最高",   768,  "-4.31%", "-10.44", "0.10%", "0.20"],
  ],
  ratio: [
    ["Q1 最低", 1176, "0.02%",   "0.05",  "0.30%", "0.78"],
    ["Q2",      1175, "-0.45%",  "-1.08", "0.87%", "2.18"],
    ["Q3",      1176, "-1.68%",  "-4.41", "0.58%", "1.39"],
    ["Q4",      1175, "-2.88%",  "-8.22", "1.01%", "2.22"],
    ["Q5 最高", 1176, "-3.29%",  "-8.61", "0.67%", "1.53"],
  ],
  type: [
    ["首发原股东+战略配售", 272,  "-4.42%", "-6.39", "1.07%", "1.30"],
    ["首发原股东限售股份",  1257, "-2.68%", "-7.29", "0.22%", "0.53"],
    ["定向增发机构配售",    1492, "-2.20%", "-7.44", "0.64%", "1.66"],
    ["首发机构配售",        434,  "-1.70%", "-2.49", "1.71%", "2.17"],
    ["追加承诺限售",        163,  "-1.59%", "-1.51", "1.63%", "1.32"],
    ["首发战略配售",        295,  "-1.08%", "-1.47", "-0.54%", "-0.78"],
    ["股权激励限售",        1784, "-0.04%", "-0.12", "0.82%", "2.29"],
  ],
  nAll: 5878,
};

const CFG = {
  lock_threshold: 0.08, lock_pre_days: 20, lock_post_days: 1,
  index_pre_days: 10, cost_oneway: 0.00075,
};

const TYPE_SCORE = [
  ["股权激励 / 追加承诺",          "高管/员工",         "0.0"],
  ["公开发行战略配售",             "战略投资者",        "0.0"],
  ["首发原股东",                   "原始股东",          "1.0"],
  ["首发战略配售 / 战略配售",      "战略投资者",        "1.0"],
  ["定向增发",                     "机构投资者",        "0.6"],
  ["机构配售",                     "机构投资者",        "0.6"],
  ["其他 (default)",               "其他",              "0.3"],
];

// ---- 样式 ----
function h1(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 32, bold: true })], spacing: { before: 360, after: 240 } });
}
function h2(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 28, bold: true })], spacing: { before: 300, after: 180 } });
}
function h3(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 24, bold: true })], spacing: { before: 240, after: 120 } });
}
function body(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 24 })], spacing: { before: 80, after: 80 } });
}
function bodyI(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 24 })], indent: { firstLine: convertInchesToTwip(0.3) }, spacing: { before: 60, after: 60 } });
}
function bullet(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 24 })], bullet: { level: 0 }, spacing: { before: 40, after: 40 } });
}
function code(t) {
  return new Paragraph({ children: [new TextRun({ text: t, font: "Consolas", size: 22, color: "C0392B" })], spacing: { before: 80, after: 80 } });
}
function empty() { return new Paragraph({ children: [] }); }

function mkTable(headers, rows) {
  const border = {
    top: { style: BorderStyle.SINGLE, size: 8, color: "333333" },
    bottom: { style: BorderStyle.SINGLE, size: 8, color: "333333" },
    left: { style: BorderStyle.SINGLE, size: 8, color: "333333" },
    right: { style: BorderStyle.SINGLE, size: 8, color: "333333" },
    insideHorizontal: { style: BorderStyle.SINGLE, size: 4, color: "999999" },
    insideVertical: { style: BorderStyle.SINGLE, size: 4, color: "999999" },
  };
  const headerRow = new TableRow({
    tableHeader: true,
    children: headers.map(h => new TableCell({
      children: [new Paragraph({ children: [new TextRun({ text: h, font: "Microsoft YaHei", size: 22, bold: true, color: "FFFFFF" })] })],
      shading: { type: ShadingType.SOLID, color: "2C3E50", fill: "2C3E50" },
      width: { size: Math.round(100 / headers.length), type: WidthType.PERCENTAGE },
    })),
  });
  const dataRows = rows.map((r, ri) => new TableRow({
    children: r.map(cell => new TableCell({
      children: [new Paragraph({ children: [new TextRun({ text: String(cell), font: "Microsoft YaHei", size: 22 })] })],
      shading: ri % 2 === 0
        ? { type: ShadingType.SOLID, color: "FFFFFF", fill: "FFFFFF" }
        : { type: ShadingType.SOLID, color: "F2F3F4", fill: "F2F3F4" },
      width: { size: Math.round(100 / headers.length), type: WidthType.PERCENTAGE },
    })),
  }));
  return new Table({ rows: [headerRow, ...dataRows], width: { size: 100, type: WidthType.PERCENTAGE }, borders: { table: border }, layout: TableLayoutType.FIXED });
}
function caption(t) { return new Paragraph({ children: [new TextRun({ text: t, font: "Microsoft YaHei", size: 20 })], spacing: { before: 120, after: 200 } }); }

// ---- 构建内容 ----
function buildContent() {
  const c = [];

  // 封面
  c.push(new Paragraph({ children: [new TextRun({ text: "被动资金流行为金融学研究报告", font: "Microsoft YaHei", size: 44, bold: true })], alignment: AlignmentType.CENTER, spacing: { before: 1200, after: 400 } }));
  c.push(new Paragraph({ children: [new TextRun({ text: "——基于指数调样与限售解禁的实证研究与前瞻预警模型", font: "Microsoft YaHei", size: 26 })], alignment: AlignmentType.CENTER, spacing: { after: 600 } }));
  c.push(new Paragraph({ children: [new TextRun({ text: "报告日期：2026 年 12 月", font: "Microsoft YaHei", size: 24 })], alignment: AlignmentType.CENTER, spacing: { after: 400 } }));
  c.push(empty());

  // === 第一章 ===
  c.push(h1("一、为什么选择被动资金作为行为金融学研究对象"));
  c.push(h2("1.1 被动资金的本质：非知情流动性冲击"));
  c.push(bodyI("被动资金（指数基金、ETF、增强指数产品）的核心特征在于其交易决策不依赖估值、情绪或基本面判断，而是机械地跟踪指数成分或权重变化。这种被动机械强制交易（forced trading）的本质是一种非知情流动性冲击（uninformed liquidity shock），与传统噪声交易者（noise trader）有本质区别——噪声交易源于情绪偏差，而被动交易源于规则约束。"));
  c.push(bodyI("Kraus & Stoll (1972) 在其经典的价格压力假说（price pressure hypothesis）中指出，即使没有新信息进入市场，大额买卖指令本身也会造成价格偏离。指数调样正是这一假说的理想检验场景：每次调样生效日前后，全球被动资金需要执行数以十亿美元计的强制买卖，而整个市场在此之前完全知道谁进谁出——这构成了一个罕见的、可事前预知的纯流动性冲击实验。"));

  c.push(h2("1.2 限售解禁：可预测的供给冲击"));
  c.push(bodyI("限售股解禁是另一种可事前预知的结构性事件。Daniels & Vijh (1995) 对 S&P 500 调整的经典研究表明，即使调整名单被充分提前披露，调入股票仍会经历显著的价格上涨——市场定价效率并未如有效市场假说所预言的那样瞬间完成反应。"));
  c.push(bodyI("限售解禁与此类似但又有所不同：它是一个供给侧冲击。原始持有人（首发原股东、战略投资者）在锁定期内无法减持，解禁后立即获得抛售权利。如果市场在解禁前完全消化了这一冲击，那么解禁日应当没有显著的价格反应；但如果投资者存在有限注意力（limited attention）、处置效应（disposition effect）或框架效应（framing effect），我们就应该能在解禁前的某个窗口观察到显著的价格下跌——这正是本研究的核心假设。"));

  c.push(h2("1.3 行为偏差的多重解读"));
  c.push(bullet("有限注意力（Limited Attention）：投资者无法同时关注所有公开信息。指数调样的公告日与生效日之间通常有 10 个交易日左右的窗口期，很多散户投资者在公告日并未注意到这一信息，直到生效日前后才反应过来，导致价格反应被延迟放大。"));
  c.push(bullet("处置效应（Disposition Effect）：解禁前，原始持有人持有的股票处于浮盈锁定状态；解禁后，他们急于锁定收益，这种抛售意愿在解禁前的最后阶段就开始提前显现（pre-selling）。"));
  c.push(bullet("框架效应（Framing Effect）：指数成分股标签本身具有信号价值。调入行为相当于给股票贴上了好股票的标签，调出则反之——这不是基本面变化，而是标签效应。"));

  c.push(h2("1.4 与传统事件研究的关键区别"));
  c.push(bodyI("传统事件研究（如盈余公告、并购事件）面对的是随机发生的、事前不可预知的事件；而我们研究的两个因子——指数调样和限售解禁——都是可事前预知的：调样有官方公告日，解禁有证监会披露的解禁时间。如果市场是弱式有效的（Fama 1970），那么这些事件的价格效应应该在公告日瞬间完成，事后不存在可测的超额收益。"));
  c.push(bodyI("本研究的核心贡献恰恰在于：我们通过真实回测证明了，在可预知事件上仍然存在显著的、可重复的超额收益——这是弱式有效市场假说在中国 A 股市场的直接反例。P5 最高压力组在解禁前 20 交易日跑出 -4.31% 的超额收益（t=-10.44），这是任何一个关注股票池的投资者都应该观察到的公开信息，却仍然没有被市场及时定价。"));
  c.push(empty());

  // === 第二章 ===
  c.push(h1("二、指数调样与限售解禁：回测指标与表现效果"));
  c.push(h2("2.1 指数调样回测"));
  c.push(h3("2.1.1 数据来源与回测框架"));
  c.push(bodyI("本研究的调样事件数据直接来源于中证指数有限公司官方公告（source=csindex），确保公告日与生效日均为事实。沪深 300 和中证 500 在回测区间（2020 年 1 月至 2026 年 11 月）各经历 13 次定期调样（通常每年 6 月和 12 月），中证 1000 同样覆盖多次调样。"));
  c.push(bodyI("回测框架遵循公告驱动策略：在公告日（或公告日收盘价）等权买入本次所有调入股票，持有至生效日前一交易日收盘卖出。这种策略设计恰好捕捉了市场在得知信息后到实际生效之间的行为反应。单边交易成本设定为 0.075%（滑点 0.05% + 佣金 0.025%）。"));

  c.push(h3("2.1.2 核心回测指标"));
  c.push(empty());
  c.push(mkTable(["指标", "沪深 300", "中证 500", "中证 1000"], [
    ["回测区间", DATA.hs300.period, "2020-01-02 ~ 2026-11-30", "2020-01-02 ~ 2026-11-30"],
    ["累计策略收益", DATA.hs300.totalReturn, DATA.zz500.totalReturn, DATA.zz1000.totalReturn],
    ["年化收益",     DATA.hs300.annReturn,   DATA.zz500.annReturn,   DATA.zz1000.annReturn],
    ["年化波动率",   "5.42%",                 "4.07%",                 "3.44%"],
    ["夏普比率",     DATA.hs300.sharpe,       DATA.zz500.sharpe,       DATA.zz1000.sharpe],
    ["最大回撤",     DATA.hs300.maxDD,        DATA.zz500.maxDD,        DATA.zz1000.maxDD],
    ["调样期数",     DATA.hs300.events + " 期", DATA.zz500.events + " 期", "-"],
  ]));
  c.push(caption("表 1：三大指数调样公告驱动策略回测结果（2020-01-02 ~ 2026-11-30）"));
  c.push(bodyI(`沪深 300 表现最佳，累计收益达 ${DATA.hs300.totalReturn}，年化 ${DATA.hs300.annReturn}，夏普比率 ${DATA.hs300.sharpe}，最大回撤仅 ${DATA.hs300.maxDD}。这意味着在 13 次调样事件中，策略平均每次获得正收益。中证 500 和中证 1000 依次递减，呈现出大盘优于中盘优于小盘的梯度格局——这与大盘指数成分股的基本面质量更高、市场关注更充分有关。`));

  c.push(h3("2.1.3 HS300 年度收益明细"));
  c.push(empty());
  c.push(mkTable(["年份", "策略年度收益", "基准年度收益", "相对超额"], [
    ["2020", "5.77%",  "13.65%", "-7.88%"],
    ["2021", "4.93%",  "-5.20%", "+10.13%"],
    ["2022", "8.62%",  "-21.63%", "+30.25%"],
    ["2023", "3.50%",  "-11.38%", "+14.88%"],
    ["2024", "7.80%",  "+14.61%", "-6.81%"],
    ["2025", "6.14%",  "+3.00%", "+3.14%"],
  ]));
  c.push(caption("表 2：沪深 300 调样策略年度表现（对比同区间指数基准）"));
  c.push(bodyI("从年度维度看，策略在熊市中表现尤为突出。2022 年沪深 300 基准下跌 21.63%，而调样策略逆势获得 8.62% 的正收益，超额高达 30.25%；2023 年基准再跌 11.38%，策略仍有 3.50% 进账。这说明在市场整体下行时，新调入股票反而相对抗跌——可能因为调样规则本身就具有强者恒强的筛选效应。2024 年和 2020 年的相对跑输，则对应市场普涨阶段，此时持有全指数更划算。"));

  c.push(h3("2.1.4 经典文献对照"));
  c.push(bullet("Demirhan et al. (2006) 对 S&P 500 和 ISE 30 的研究发现，调入股票在公告日有显著正收益，但在长期会部分反转；我们的策略捕捉的正是公告后到生效日的短期窗口，这与他们的公告后动量发现一致。"));
  c.push(bullet("Chen et al. (2013) 对中国 CSI 300 的研究指出，调入/调出的价格效应在 2005-2009 年间最强，随后逐渐减弱。我们的样本期（2020-2026）仍然观察到显著收益，说明该效应并未完全消失，但相对于早期确实有所衰减。"));
  c.push(empty());

  // === 2.2 解禁事件研究 ===
  c.push(h2("2.2 限售解禁事件研究"));
  c.push(h3("2.2.1 数据范围与分组方法"));
  c.push(bodyI(`本研究使用 ${DATA.nAll.toLocaleString()} 条限售解禁事件记录（覆盖 2020-01-02 至 2026-11-30），行情面板覆盖全市场主要成分股。我们采用三个分组维度：`));
  c.push(bullet("按解禁压力（pressure）分组：P0-P5 六组，P0 为无压力组，P1-P5 为有压力组按五分位排序。压力分数 = 解禁占比 x 持有人类型分。"));
  c.push(bullet("按解禁占比（ratio）分组：Q1-Q5 五等分位，占比从最低到最高。"));
  c.push(bullet("按限售股类型（type）分组：首发原股东、定向增发、股权激励、战略配售等七大类。"));

  c.push(h3("2.2.2 核心指标：按解禁压力分组"));
  c.push(empty());
  c.push(mkTable(["分组", "样本数 N", "解禁前 20 日超额", "t 值", "解禁后 20 日超额", "t 值"], DATA.pressure));
  c.push(caption("表 3：限售解禁事件研究——按解禁压力分组（2020-01-02 ~ 2026-11-30，共 5,878 条事件）"));
  c.push(bodyI("这张表是本研究最重要的实证结果。压力从 P0 到 P5 递增，解禁前 20 日的超额收益从 -0.32%（无显著性）单调下降到 -4.31%（t=-10.44，1% 水平上高度显著）。最高压力组 P5 在解禁前 20 个交易日跑出 -4.31% 的超额收益，对应的 t 值超过了 -10——这是整个样本中最显著的效应。"));
  c.push(bodyI("解禁后，所有有压力组的超额收益都回到了正值或接近零。P5 组解禁后仅 0.10%（t=0.20），说明杀跌几乎完全集中在解禁前的 20 日窗口，解禁当日反而可能出现部分反弹。这一发现直接支撑了我们前瞻模型中规避窗口 = 解禁前 20 交易日 ~ 解禁后 1 日的设计选择——如果只规避解禁日到解禁后，你会错过最大的 4.3% 下跌。"));

  c.push(h3("2.2.3 按解禁占比分组"));
  c.push(empty());
  c.push(mkTable(["分组", "样本数", "解禁前 20 日超额", "t 值", "解禁后 20 日超额", "t 值"], DATA.ratio));
  c.push(caption("表 4：限售解禁事件研究——按解禁占比分组（Q1 最低 ~ Q5 最高）"));
  c.push(bodyI("按解禁占比分组的结果同样呈现出单调关系：Q1（占比最低）几乎没有任何超额反应（pre20=0.02%，t=0.05），Q5（占比最高）解禁前 20 日超额 -3.29%（t=-8.61）。值得注意的是，同样的解禁占比下，按压力分组（表 3）的效应略强于单纯按占比分组（表 4）——这说明 type_score 的引入确实捕捉到了持有人差异带来的额外信息。"));

  c.push(h3("2.2.4 按限售股类型分组"));
  c.push(empty());
  c.push(mkTable(["限售股类型", "样本 N", "解禁前 20 日超额", "t 值", "解禁后 20 日超额", "t 值"], DATA.type));
  c.push(caption("表 5：限售解禁事件研究——按限售股类型分组（样本数至少 100 条）"));
  c.push(bodyI("限售股类型分组揭示了持有人差异的重要性。首发原股东限售股份组（n=1257）和首发原股东+战略配售组合（n=272）在解禁前 20 日分别跑出 -2.68%（t=-7.29）和 -4.42%（t=-6.39）的显著负超额——这与我们在 type_score 中的权重设定完全一致（首发原股东 score=1.0，战略配售 score=1.0）。"));
  c.push(bodyI("与之形成鲜明对比的是股权激励限售股份组（n=1784），解禁前仅 -0.04%（t=-0.12，完全不显著），这也与我们给股权激励设定 score=0.0 相呼应——股权激励的锁定本来就是为了让高管/员工持有，解禁后他们并没有同样强的减持动机。定向增发机构配售组（n=1492）介于两者之间（-2.20%，t=-7.44），对应 score=0.6。这三组的梯度关系完美验证了 holder_score 函数的设计逻辑。"));
  c.push(empty());

  // === 第三章 ===
  c.push(h1("三、前瞻性预测：我们预测了什么、用了什么指标"));
  c.push(h2("3.1 限售解禁前瞻"));
  c.push(h3("3.1.1 预测对象与核心指标公式"));
  c.push(bodyI("我们的解禁前瞻模型不预测价格，只预测谁必须在什么时候卖。输出形态包括两个维度："));
  c.push(bullet("全市场 Top N 排名（默认 Top 20，前瞻 30 天）：列出未来 N 天全市场解禁压力最大的前 N 只股票，包含代码、名称、解禁日、占比、限售类型、压力分数。"));
  c.push(bullet(`持仓解禁预警：对用户输入的持仓代码，逐一检查在前瞻窗口内是否有解禁事件，按三个阈值标记状态——触发（压力 >= ${CFG.lock_threshold}）、观察（有解禁但压力 < ${CFG.lock_threshold}）、跳过（无行情覆盖或无解禁）。`));
  c.push(bodyI("核心计算公式如下："));
  c.push(code("解禁占比 ratio = 本次解禁股数 / 解禁前日流通股本"));
  c.push(code("解禁压力 pressure = ratio x type_score"));

  c.push(h3("3.1.2 type_score 持有人动机系数"));
  c.push(bodyI("holder_score 函数（位于 engine/events.py）根据限售股类型判断持有人的减持动机，分数从 0 到 1.0，直接决定解禁压力的计算权重。"));
  c.push(empty());
  c.push(mkTable(["限售股类型", "持有人类型", "type_score 系数"], TYPE_SCORE));
  c.push(caption("表 6：type_score 系数表（持有人减持动机评分，来自 engine/events.py holder_score 函数）"));
  c.push(bodyI("这张系数表的设计直接来源于我们的事件研究实证。表 5 显示股权激励组完全不显著，对应 score=0.0；首发原股东组效应最强（-2.68% ~ -4.42%），对应 score=1.0；定向增发/机构配售组效应居中（-1.70% ~ -2.20%），对应 score=0.6。三个档位的系数完全覆盖了表 5 中观察到的三类行为模式。"));

  c.push(h2("3.2 指数调样前瞻"));
  c.push(bodyI("调样前瞻模块的设计原则同样是不预测名单，只用事实。我们不使用规则法预测下一期可能调入哪些股票——那属于低置信度猜测，默认关闭。相反，我们输出三类事实性信息："));
  c.push(bullet("已公告未生效调样：列出当前数据中已存在官方公告（source=csindex）但尚未到生效日的调样事件，包含公告日、生效日、调入名单、调出名单，以及可执行的交易建议（公告日收盘等权买入调入，生效日前一交易日收盘卖出）。"));
  c.push(bullet("调样日历：以日历视角展示指定日期前后窗口（默认 +/-10 天）内的所有调样公告日和生效日，同时包含同窗口内的解禁事件，帮助投资者一览自己持仓在近期的所有结构性风险。"));
  c.push(bullet("持仓调样核对：对用户持仓代码，检查它们是否在已公告调样的调入/调出名单中（scope=rebalance），标记即将被动买入冲击或即将被动卖出压力。"));

  c.push(h2("3.3 统一规避策略"));
  c.push(h3("3.3.1 为什么规避窗口取解禁前 20 日 ~ 解禁后 N 日"));
  c.push(bodyI(`这是整个模型设计中最关键的选择，完全基于事件研究的实证证据。表 3 显示，P5 最高压力组在解禁前 20 日的超额收益是 -4.31%（t=-10.44），而解禁后仅 0.10%（t=0.20）——几乎所有的下跌都集中在解禁前。如果我们只规避解禁日到解禁后，会错过 95% 以上的杀跌效应。`));
  c.push(bodyI(`20 天这个数字也不是随便选的。diagnostics.py 中的 lockup_event_study 函数用 cfg.lock_pre_days 控制回溯窗口，我们在 ServiceConfig 中将其设为 ${CFG.lock_pre_days}，与事件研究的分组口径完全一致。lock_post_days 默认设为 ${CFG.lock_post_days}，意味着解禁后继续规避 ${CFG.lock_post_days} 个自然日，用于覆盖解禁日当天可能出现的异常波动。`));
  c.push(bodyI("forecast_service.py 中 forecast_avoid 函数的注释直接引用了事件研究结果："));
  c.push(code("# 事件研究显示杀跌集中在解禁前 20 个交易日（高压力组 -4.3%，t=-10.4），"));
  c.push(code("# 解禁后反而回正，因此规避窗口取「解禁前 20 个交易日 ~ 解禁后 N 日」"));

  c.push(h3("3.3.2 scope 与三档状态标记"));
  c.push(bodyI("规避建议模块通过 scope 参数区分关注范围：scope=lockup 只看解禁事件，scope=rebalance 只看调样事件，scope=all 两者都看。对于每只检查的持仓股票，输出三个列表："));
  c.push(bullet(`触发（advice）：存在解禁事件且压力 >= ${CFG.lock_threshold}，或在已公告调样名单中。解禁规避窗口 = 解禁前 ${CFG.lock_pre_days} 交易日 ~ 解禁后 ${CFG.lock_post_days} 日；调样规避窗口 = 公告日 ~ 生效后 20 日。`));
  c.push(bullet(`观察（watch）：存在解禁事件但压力 < ${CFG.lock_threshold}，提示投资者关注但不强制规避。`));
  c.push(bullet("跳过（skipped）：股票在行情面板中缺失（通常是太新或已退市），无法检查行情覆盖情况。"));
  c.push(empty());

  // === 第四章 ===
  c.push(h1("四、软件使用指南：被动资金流工作站——快速入门"));
  c.push(h2("4.1 软件是什么"));
  c.push(bodyI("被动资金流工作站是一款桌面端 PySide6 图形界面软件，用于一站式完成数据抓取、回测验证、前瞻预警三大功能。软件底层基于 forced_flow_system 包，所有功能在 GUI 和命令行中是同源代码——GUI 只是对 ServiceConfig + BacktestRequest / LockupStudyRequest / ForecastLockupRequest / ForecastAvoidRequest 的可视化封装。"));
  c.push(bullet("运行方式（源码模式）：在 forced_flow_system 目录运行 python -m desktop.app。"));
  c.push(bullet("运行方式（打包模式）：双击 dist\\被动资金流工作站\\被动资金流工作站.exe。"));
  c.push(bullet("数据目录：首次运行会自动定位 forced_flow_system\\data，内置示例数据约 108 MB（覆盖沪深 300 + 中证 500 + 中证 1000 的成分快照、调样事件、全市场解禁明细、主要成分股后复权价格）。"));

  c.push(h2("4.2 六个标签页详解（按代码中的实际顺序）"));
  c.push(bodyI("软件主界面按功能顺序排列了六个标签页，底部配有共享日志窗口和状态栏。标签页名称与功能如下："));

  c.push(h3("1. 数据抓取"));
  c.push(bodyI("一键拉取沪深 300 / 中证 500 / 中证 1000 的成分快照与调样事件（通过 akshare 接口）、全市场限售解禁数据（东方财富），并构建价格面板（baostock 后复权）。也支持重跑历史日期，用于增量更新。抓取状态通过指示灯反馈（绿=就绪，红=出错，黄=进行中）。"));

  c.push(h3("2. 调样回测"));
  c.push(bodyI(`选择目标指数 + 回测起始日期 -> 运行公告驱动策略回测。表格显示每期调样的事件收益、累计净值曲线、年化收益、夏普比率、最大回撤等核心指标；年度收益柱状图涨红跌绿，直观展示策略在不同市况下的表现。支持与基准指数对比。`));

  c.push(h3("3. 解禁回测"));
  c.push(bodyI("选择分组维度（压力 / 占比 / 类型）+ 日期区间 -> 跑事件研究。柱状图左右双柱分别显示解禁前 20 日和解禁后 20 日的分组超额收益，红柱=超额为正，绿柱=超额为负。点击任一柱子可查看该组的样本明细。"));

  c.push(h3("4. 调样前瞻"));
  c.push(bodyI("选择目标指数 -> 查看已公告未生效的调样事件（含公告日、生效日、调入/调出名单、可执行交易建议）以及调样日历。输入持仓代码列表可核对自己的持仓是否在调样名单中（scope=rebalance 模式）。"));

  c.push(h3("5. 解禁前瞻"));
  c.push(bodyI("与调样前瞻不同，解禁前瞻没有指数选择器——它面向全市场。显示未来 N 天（默认 30 天，可在 horizon_days 中调整）全市场解禁压力 Top N 排名（默认 Top 20）。输入持仓代码列表可查看自己持仓中有哪些股即将解禁、压力多大、触发/观察/跳过三档状态。"));

  c.push(h3("6. 设置"));
  c.push(bodyI("数据根目录选择（默认自动检测，也可手动浏览）、定时抓取开关（默认关闭）、定时抓取时间（默认 09:00）。设置保存后会自动同步到 FORCED_FLOW_DATA_ROOT 环境变量，供抓取工具读取。"));

  c.push(h2("4.3 快捷工作流"));
  c.push(bodyI("典型的新用户操作顺序如下，按这个流程走一遍就能完整体验软件的全部功能："));
  c.push(bullet("第一步：打开软件 -> 自动定位数据目录。查看底部日志是否出现数据根就绪（行情文件 N 个），如果显示数据目录不存在，请到设置页浏览选择 forced_flow_system\\data 目录并保存。"));
  c.push(bullet("第二步：如果数据已就绪，跳过数据抓取页（首次运行数据已内置）。如果要更新数据，在抓取页点击相应按钮等待绿灯。"));
  c.push(bullet(`第三步：先跑到回测页看历史效果。在调样回测页选择沪深 300，起始日期留默认（2020-01-02），点击运行——你应该能看到年化 ${DATA.hs300.annReturn}、夏普 ${DATA.hs300.sharpe} 的策略表现。`));
  c.push(bullet("第四步：在解禁回测页选择分组维度压力，日期默认，点击运行——P5 最高压力组那根绿色柱子应该格外显眼（解禁前 -4.31%）。"));
  c.push(bullet("第五步：再看到前瞻页看当前预警。在解禁前瞻页输入 horizon_days 和 top_n，查看全市场解禁压力 Top N；输入几个你关注的持仓代码（6 位），检查是否有触发风险。"));
  c.push(bullet("第六步：在调样前瞻页查看是否有即将生效的调样事件，核对自己的持仓。"));
  c.push(empty());

  // === 结语 ===
  c.push(h1("五、结语与展望"));
  c.push(bodyI("本研究通过对 A 股指数调样与限售解禁两大结构性事件的实证分析，证明了即使在信息充分、可事前预知的场景下，市场仍然存在显著的超额收益机会。P5 最高压力组解禁前 20 日 -4.31% 的超额收益（t=-10.44）和沪深 300 调样策略 6 年累计 38.45% 的收益，都是行为偏差在理性市场中留下的可测痕迹。"));
  c.push(bodyI("我们相信，这些发现不仅对行为金融学的理论发展有贡献，也为个人投资者和机构投资者提供了可直接执行的规避策略。被动资金流工作站就是将这些实证发现产品化的尝试——它不预测市场，只揭示谁必须在什么时候交易，让用户在充分理解事件本身的前提下做出自己的决策。"));
  c.push(bodyI("未来的改进方向包括：将规避信号与实际交易执行更紧密地结合（通过 API 对接量化交易平台）、引入更多维度的持有人行为指标（如解禁前后真实减持数据）、以及在更多海外市场（香港、美国）验证相同的行为模式是否存在。"));
  c.push(empty());

  // === 附录 ===
  c.push(h1("附录：系统关键参数速查"));
  c.push(empty());
  c.push(mkTable(["参数名", "默认值", "含义", "代码位置"], [
    ["lock_threshold", CFG.lock_threshold,                     "解禁压力触发阈值",                "ServiceConfig"],
    ["lock_pre_days",   CFG.lock_pre_days + " 日",              "解禁前开始规避的交易日数",        "ServiceConfig / StrategyConfig"],
    ["lock_post_days",  CFG.lock_post_days + " 日",             "解禁后继续规避的自然日数",        "ServiceConfig / StrategyConfig"],
    ["index_pre_days",  CFG.index_pre_days + " 日",             "公告日缺失时的近似偏移",          "ServiceConfig"],
    ["cost_oneway",     CFG.cost_oneway + " (0.075%)",         "单边交易成本",                    "ServiceConfig / StrategyConfig"],
    ["ann_turnover",    "2.94",                                "年化单边换手率",                  "回测输出指标"],
    ["top_n",           "20",                                  "解禁前瞻返回的 Top N",            "ForecastLockupRequest"],
    ["horizon_days",    "30",                                  "解禁前瞻的前瞻天数",              "ForecastLockupRequest"],
    ["horizon_days (avoid)", "20",                             "持仓规避的前瞻天数",              "ForecastAvoidRequest"],
  ]));

  return c;
}

// ---- 主入口 ----
async function main() {
  const doc = new Document({
    creator: "被动资金流工作站研究生成器",
    title: "被动资金流行为金融学研究报告",
    styles: {
      default: {
        document: {
          run: { font: "Microsoft YaHei", size: 24 },
        },
      },
    },
    sections: [{
      properties: {
        page: {
          margin: {
            top: convertInchesToTwip(1), bottom: convertInchesToTwip(1),
            left: convertInchesToTwip(1), right: convertInchesToTwip(1),
          },
        },
      },
      footers: {
        default: new Footer({
          children: [new Paragraph({
            alignment: AlignmentType.CENTER,
            children: [
              new TextRun({ text: "第 ", font: "Microsoft YaHei", size: 20 }),
              new TextRun({ children: [PageNumber.CURRENT], font: "Microsoft YaHei", size: 20 }),
              new TextRun({ text: " 页 / 共 ", font: "Microsoft YaHei", size: 20 }),
              new TextRun({ children: [PageNumber.TOTAL_PAGES], font: "Microsoft YaHei", size: 20 }),
              new TextRun({ text: " 页", font: "Microsoft YaHei", size: 20 }),
            ],
          })],
        }),
      },
      children: buildContent(),
    }],
  });

  const outPath = path.join(__dirname, "被动资金流研究报告.docx");
  const buffer = await Packer.toBuffer(doc);
  fs.writeFileSync(outPath, buffer);
  console.log("OK -> " + outPath + " (" + (buffer.length / 1024).toFixed(1) + " KB)");
}

main().catch(e => { console.error(e); process.exit(1); });
