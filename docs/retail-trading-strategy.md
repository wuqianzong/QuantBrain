# Retail trading strategy: where to look for an edge, and why

Version 1.0, 2026-10-01. Owner: the operator. This document sets direction.
It ranks above individual studies: every new research programme should say
which principle it follows. How research is done (frozen specs, data tiers,
scoring) is governed by the [agent charter](../agent/config/charter.md); this
document decides where that process is pointed.

## Thesis

**Find arenas where institutions are relatively weak, payers are relatively
many, and the data is relatively little mined. Trade only those whose costs
are small next to their moves and that we can reach and survive.**

No arena is perfect, and the criteria pull against each other: uncrowded
markets usually cost more, and cheap markets are crowded. The aim is the best
trade-off, and a portfolio of several imperfect arenas rather than one perfect
one.

Every candidate arena (an instrument group, a data source, a time window) is
scored on six criteria before any strategy research starts:

| Criterion | Question |
|---|---|
| Institutions weak | Are institutions constrained here, or is it too small for them? |
| Payers present | Who trades here for reasons other than profit, or needs to offload risk? |
| Data little mined | How few people have studied this data, or processed it this way? |
| Cost small next to the move | Do spread and financing take a small share of the typical move? |
| Reachable | Can we trade it at our broker and test it on enough history and breadth? |
| Instrument risk | How large are its shocks, gaps, stress spreads and regime breaks (pegs, devaluations, negative prices), measured over its full history? |

These criteria screen arenas; they do not rank them precisely or exclude
them. The rules for applying them:

- **Institutions weak** must name a specific constraint (capacity, mandate,
  holding period, forced execution), or say "unknown". Less crowding alone
  does not mean weaker competition.
- **Payers present** must explain why our particular position earns their
  payment, not just that payers exist.
- **Cost** is screened with a volatility-based ratio. The binding cost test is
  applied per strategy, using its horizon, turnover, direction-specific
  financing and expected gross edge.
- **Risk** is screened from historical shocks and gaps. Sizing comes from
  stress tests (historical and hypothetical scenarios, stressed execution
  costs, margin, portfolio-wide losses), never from a historical worst case
  treated as a ceiling.
- Judgement scores are never added into one total.

Every research candidate must answer one question: **what payment can we
capture here, why can we capture it, and what observation would prove us
wrong?**

The sections below explain the reasoning behind each criterion.

## 1. The position we are in

A retail trader competes with banks, funds and market makers in the same
prices, under different conditions. A sound strategy starts from an honest
list of both.

### 1.1 Shortcomings

| Shortcoming | Evidence in this repository |
|---|---|
| **Costs are high relative to most edges.** Retail pays the full bid/ask spread plus slippage, and a financing markup of about 0.8% a year per side on positions held overnight. | Many effects are real before costs and die on the spread: gotobi (+1.8-3.5 bps, t 3-5), fixing reversals (gross PF 1.085), overnight fade (+0.04 R). The intraday USD seasonality is worth about 0.7 pips a day against a 1.6-pip round trip. Dollar carry is cancelled by the markup. |
| **We see the same data as everyone.** Major-pair price history is public and has been mined by millions of traders and thousands of funds. | About 50 price-only FX families tested here are roughly zero even before costs ([FX lab record](architecture/fx-lab-research-record.md)). |
| **No speed and no order-flow view.** We cannot react in milliseconds or see who is trading. | Overreaction after news reverses within seconds to minutes, below what retail can trade ([spike studies](architecture/spike-move-studies.md)). |
| **Few independent bets.** Seven USD majors move largely together, which amounts to 2-3 independent bets. | Statistical tests on majors run out of untouched data quickly. The whole 2005-2014 holdout was spent in one day of testing. |
| **Limited time and attention.** One person, part-time. | Discretionary monitoring cannot scale; systems must run unattended and alert. |
| **Behavioural risk.** The temptation to tweak, add leverage or chase losses. | Regulators report that 74-89% of retail CFD/FX accounts lose money (ESMA). |

### 1.2 Advantages

| Advantage | Why it matters |
|---|---|
| **Small size.** No market impact, so we can trade edges too small or illiquid for institutions. | Funds ignore strategies that cannot absorb millions; we can live inside them. |
| **No benchmark, no clients, no deadline.** We can hold for weeks, sit flat for months, and wait for the right setup. | Funds must stay invested and avoid career risk; patience is a real edge. |
| **Flexibility.** We can switch markets, instruments and timeframes within days. | No mandate restricts us to one asset class. |
| **Cheap computing and AI agents.** Research capacity that once needed a team is now available to one person. | Stage-3 research loops (generate, test, monitor) are affordable. |
| **Human experience in the loop.** The operator's market intuition can select which ideas are worth testing. | Good priors mean fewer tests and fewer lucky false discoveries. P1/P2 came from experience, not mining. |
| **A working edge already exists.** P1/P2 has positive evidence (EUR/USD t = 2.75 over 442 trades) and live monitoring. | It is the base to protect, extend and diversify around. |

### 1.3 Compared with institutions

Banks, hedge funds, asset managers and market makers set most prices. They are
stronger in almost every resource, but they carry constraints a retail account
does not. The strategy is to compete only where their constraints bind and to
stay out of the way where their resources decide.

**Advantages over institutions, and how to use them**

| Advantage | Why institutions lack it | How we use it |
|---|---|---|
| **Small size, so no market impact** | A fund needs strategies that absorb tens or hundreds of millions. Anything with a capacity below that is not worth its overhead, and their own trading moves prices. | Target small-capacity edges: niche CFDs, crosses, exotics, short-lived windows. Never size a strategy beyond what its market absorbs without moving price. |
| **No benchmark, no career risk** | Managers are judged against an index and against peers. Being different and wrong gets them fired, so they herd into the same trades and avoid unconventional ones. | Hold positions that look odd or uncomfortable: concentrated, flat for months, or against the consensus when the evidence supports it. Avoid the crowded institutional trades they all hold. |
| **No clients, no redemptions** | Investors withdraw after losses, forcing funds to sell at the worst time. Risk limits (VaR, stop-loss mandates) force cuts in volatile markets. | Hold through drawdowns that would force a fund out. After forced deleveraging (crashes, margin spirals), be a careful buyer of what others must sell, with strict risk limits (P1). |
| **No reporting calendar** | Quarter-end and year-end reporting, window dressing, index rebalancing, hedge-ratio resets and risk-limit resets create flows at known dates, whatever the price. | Trade around those flows when the expected move exceeds our cost (source D). We are never part of the flow ourselves. |
| **No mandate restrictions** | Mandates restrict asset classes, leverage, shorting, liquidity and instruments. Insurers and pensions must hedge or hold certain assets by rule. | Move freely across FX, metals, energy, agriculture and indices, long or short. Harvest premia that exist because regulated investors are forced to hedge or hold. |
| **Fast organisational decisions** | New data, tools and strategies pass committees, compliance and IT projects that take months. | Adopt new tools first. AI processing of public text and data is the current example. Use a new data source before it becomes standard institutional practice. |
| **No overhead hurdle** | A strategy must cover salaries, data contracts and infrastructure before it is worth running. | Run edges that are too small to support a team but profitable for one person with an AI agent. |
| **Fine position sizing** | Futures and institutional lots come in large fixed sizes. | OANDA trades down to one unit, so a small account can still diversify across dozens of instruments with exact risk. |

**Shortcomings against institutions, and how to avoid them**

| Shortcoming | What institutions have | How we avoid it |
|---|---|---|
| **Costs** | Interbank spreads a fraction of ours, negotiated commissions, and financing near benchmark rates. Our financing carries a markup of about 0.8% a year per side. | Do not compete in cost-sensitive strategies (scalping, high-turnover statistical arbitrage, carry). Trade rarely, hold longer, and choose instruments by cost per unit of movement. |
| **Speed and technology** | Co-located servers reacting in microseconds. | Never compete on speed. No news-speed trading, no intraday latency-sensitive entries. Work at horizons where hours of delay do not matter. |
| **Information and order flow** | Banks see client order flow. Funds buy alternative data, news feeds and economists. | Do not try to know first. Use public, under-used data processed carefully (source B), at horizons where the information spreads slowly, after institutions have traded the headline. |
| **Instruments and access** | Futures, options, swaps, bonds, cheap shorting and direct market access. | Design within CFDs and spot FX. Avoid strategies that need options or tight stops in fast markets, where broker spreads widen and stops slip. |
| **Counterparty and platform** | Trade with many dealers on exchanges, with best-execution oversight. | Our broker is also our counterparty and sets the price. Use a regulated broker, record every fill and its slippage, compare live costs with the model, and keep a plan to switch brokers. |
| **Research scale and peer review** | Teams of researchers, independent model review, and decades of clean data. | Replace the team with process: pre-registration, a holdout ledger, the AI research agent, and t > 3 for mined ideas (P8, P10). |
| **Risk governance** | Independent risk teams, limits enforced by people who do not trade. | Put risk rules in code where they cannot be overridden in the moment: kill-switches, leverage caps, drift monitors, and a written promotion gate for every change (P1, P9). |
| **Diversification breadth** | Hundreds of markets and strategies across asset classes. | Breadth through many small strategies on OANDA's CFD range, each sized finely, under one portfolio risk budget (P6). |

### 1.4 The competitive map

| | Institutions strong here | Institutions constrained here |
|---|---|---|
| **We are strong** | Medium-horizon trend in liquid markets: shared ground. Survivable because the premium is large and paid for risk, not skill (source A). | **Our best ground.** Small-capacity niches, uncrowded instruments, holding through forced selling, unconventional positions, new AI-processed data, edges below a fund's overhead. |
| **We are weak** | **Stay out.** Speed, order flow, news trading, high-turnover arbitrage, carry, anything needing low costs or options. | Only with care: calendar flows and forced-seller liquidity, where the move must clearly exceed our cost and the risk is capped. |

**The strategy in one sentence:** stand where institutions are constrained
and we are free, take the risk premia that are large enough to share, and
stay out of every contest decided by speed, cost or private information.

## 2. Where the money comes from

Before costs, trading is roughly zero-sum: every profit is someone else's
payment. A retail trader cannot win the contest institutions are built for
(speed, order flow, research staff). So the strategy is to choose
counterparties who pay for reasons other than being out-competed: they need
something from the market and accept a price for it, or they are constrained,
or they are slower than we are in one specific place.

Liquidity alone is not an edge. What matters is the presence of participants
who trade for reasons other than profit (hedgers, corporates, index funds,
central banks, people who must trade at a set time). Liquid markets such as FX
are full of them, but banks compete for their flow through the spread. Retail
can reach only the part that does not depend on speed: risk premia, and flows
whose timing is known in advance.

There are six sources of profit, ranked for this account:

| | Source of profit | Who pays, and why | Why retail can capture it | Retail fit | Evidence so far |
|---|---|---|---|---|---|
| **A** | **Be paid for carrying risk others want to shed.** Diversified trend following, commodity hedging pressure, carry where financing allows. | Hedgers and investors who pay to offload price risk, and who sell in crises. Trend following is paid partly as crisis insurance. | Slow, few trades, low cost share. Does not need speed or private data. Small size fits easily. | **Strong** | Positive gross trend on 49 non-FX CFDs in every era (Profile 8). P1/P2 is a selective short-horizon version. FX carry is cancelled by the OANDA markup. |
| **B** | **Have information other retail traders do not use.** Public but unprocessed data: CFTC positioning, economic surprises against consensus, central-bank text, commodity inventories, cross-asset signals, broker order and position books. | Traders who react to the same events later or less accurately. | AI models now make reading and scoring text and reports nearly free. This advantage is new, and most retail traders do not use it yet. | **Strong, mostly untested** | OANDA position books are weak at hourly resolution. Economic surprises, COT and text are untested. |
| **C** | **Trade where few competitors are.** Less-traded CFDs (agricultural, smaller indices, metals other than gold), exotic and cross FX pairs, small-capacity edges. | Whoever trades there. Edges persist because funds cannot deploy size and most retail traders stay on the majors. | Small size is an advantage only here. | **Good, but cost-gated** | Untested here. Spreads are wider, so every idea must pass the cost rule (P2). |
| **D** | **Trade around flows that must happen at known times.** Fixings, month-end and quarter-end rebalancing, settlement days, index changes, central-bank decision days. | Corporates, passive funds and hedgers who need the trade done at a time, not at a price. | The calendar is public. No speed is needed if the move is large enough. | **Weak to moderate:** most such moves are smaller than retail costs | Gotobi is real but cost-dead. Month-end hedging failed. The FOMC-day premium survives costs (H-002). |
| **E** | **Exploit predictable behaviour of other retail traders.** Crowd positioning extremes, stop-loss clusters, round-number orders. | Other retail traders, 74-89% of whom lose. Most of their losses go to the spread, a little to whoever systematically takes the other side. | We can see retail positioning in OANDA's books. | **Weak** | The daily contrarian book rule made +218 pips/yr with t 0.8; stop-cluster and positioning features showed nothing at hourly resolution. |
| **F** | **Be patient where institutions are constrained.** Provide liquidity after forced selling (margin calls, crashes, deleveraging), and hold through windows that funds' reporting and risk limits cannot. | Forced and constrained sellers. | No benchmark, no redemptions, no quarter-end. | **Moderate, high risk:** easy to catch a falling knife | Untested. Needs strict risk rules (P1). |

**Strategy in one sentence:** build the core from **A** (risk premia across
diversified markets, with P1/P2 as the FX component), grow new edges from
**B** (information others do not process) and **C** (markets others do not
trade), and take **D** to **F** only where the expected move clearly exceeds
cost.

### 2.1 Strategic angles

The sources above say who pays. The angles below say how to put ourselves
where the payment can be collected. They are grouped by the dimension in which
a retail trader can be different. Each line follows the same reasoning: what
others do, why we can do otherwise, and what to test.

| Dimension | Angle | Why it can work for retail | Example to test | Fit |
|---|---|---|---|---|
| **Data** | **Use data others ignore, not data no one has.** Free official data is under-used by retail: CFTC positioning, central-bank calendars and statements, economic surprises, commodity inventories, OANDA's own order and position books. | Most retail traders look only at price charts. Institutions use this data, but often at horizons or in instruments too small for them. | Weekly CFTC speculative positioning extremes and their changes on currency and commodity CFDs, at 1-4 week horizons | High |
| **Data** | **Process faster at breadth, not faster in time.** Use AI to read and score text such as central-bank statements, minutes and news. | Reading 50 central-bank statements consistently used to need an analyst team. An AI does it for pennies. Information that spreads over days, not milliseconds, is reachable. | Score the hawkish or dovish shift of each statement against the previous one, then measure the currency's drift over the following 1-10 days | High, untested |
| **Data** | **Slow-moving public information drifts.** Markets often under-react to surprises that change a trend, such as a data series turning or a policy cycle starting. | No speed needed. The edge is in the days after, when institutions have already traded the headline. | The cumulative direction of economic surprises in the last 1-3 months, compared with the currency's direction | Medium-high |
| **Arena** | **Go where funds cannot fit.** Small CFDs, crosses and exotics, small regional indices. | A fund cannot move meaningful money there, so edges persist. We can, because we are small. | Trend and carry on the less-traded half of OANDA's 120+ instruments, cost-gated | Medium-high |
| **Arena** | **Go where other retail traders do not.** Retail crowds EUR/USD, GBP/USD, gold and the US indices. Agricultural, energy and smaller metal CFDs see little retail flow. | Less retail flow means fewer copycat systems competing for the same simple signal. | Compare the Profile 8 trend signal on crowded vs uncrowded instruments | Medium |
| **Arena** | **Trade the relationship, not the direction.** Relative value between related instruments: gold vs silver, Brent vs WTI, one index vs another, commodity currencies vs their commodity. | Retail rarely trades spreads. Funds do, but at larger scale on futures. A spread removes most market risk, so a small edge becomes a usable one. | Mean reversion of the spread between related CFD pairs when it stretches beyond its usual range, with a fundamental reason the link holds | Medium, untested |
| **Counterparty** | **Trade against people who must trade.** Hedgers, corporates, passive funds and central banks trade for reasons other than profit, which supplies liquidity at a predictable cost. | This is your example. It is sustainable because their need never goes away. | Already tested: fixings (too small), gotobi (too small), FOMC (survives costs). Next: commodity roll and hedging pressure, quarter-end flows on indices. | Medium |
| **Counterparty** | **Take the other side of typical retail mistakes.** Retail tends to cut winners early and let losers run, crowd one side, and place stops at obvious levels. | We can see the crowd in OANDA's books, and the losing side of the crowd is systematic. | Daily crowd-positioning extremes on many instruments, not only EUR/USD, at multi-day horizons | Low-medium |
| **Horizon** | **Hold for days to weeks.** High-frequency firms dominate seconds to minutes, and large asset allocators move over quarters. | Days to weeks needs no speed and pays little cost relative to the move. It is also where patience is rewarded. | All new hypotheses default to multi-day holding. P1/P2 already lives here. | High |
| **Horizon** | **Wait for rare, high-quality setups.** We can stay flat for months, which a fund paid to be invested cannot. | Selectivity raises the average trade. P1/P2's selective trigger raised gross edge per trade about sixfold over generic trend. | Add a "do nothing unless" filter to each strategy, judged on fresh data | Medium |
| **Payoff shape** | **Own the payoff shape others avoid.** Most retail systems have a high win rate, small gains and rare large losses (grids, martingale, tight targets). Be the opposite: small, frequent losses and occasional large gains (trend following, breakouts with stops). | The large-loss shape is popular because it feels good. The large-gain shape is under-owned because it feels bad, and it is paid accordingly. | Measure the skew of every candidate. Prefer positive skew at equal Sharpe. | High (P1/P2 and Profile 8 already have this shape) |
| **Payoff shape** | **Be paid for patience in drawdowns.** Strategies with long flat periods are hard for funds to hold because clients leave. | No clients, so no forced exit at the bottom. | Accept long flat periods in trend portfolios; size so they can be survived | High |
| **Cost** | **Choose the cheapest risk.** Compare instruments by cost per unit of volatility, not by spread. An index CFD that moves 1% a day for a 1-point spread is far cheaper to trade than a currency that moves 0.5% for 1.5 pips. | Retail costs are fixed per trade, so instrument choice is the biggest cost lever we have. | Rank all OANDA instruments by spread and financing relative to daily range, and restrict new strategies to the cheapest half | High, and quick |
| **Cost** | **Use the cheapest execution.** Account type (raw spread plus commission), time of day (the tightest-spread hours) and order type. | Small accounts can switch brokers and accounts freely. | The break-even cost check (section 4) | High |
| **Portfolio** | **Many small, unrelated edges beat one big edge.** Breadth is the one free improvement: with independent strategies, Sharpe grows with the square root of their number. | AI agents make running and monitoring many small systems feasible for one person. | P1/P2, Profile 8, a data-driven strategy and an uncrowded-arena strategy, combined under one risk budget | High |
| **Longevity** | **Staying in the game is itself an edge.** Most retail traders quit or blow up within a year or two. A small edge compounded for ten years beats a large edge for one. | Nothing forces us to stop except our own risk-taking. | Enforced by P1 (survive first) and the drift monitor | Foundation |

**How the angles combine.** The core plan uses the highest-fit angles
together:

- multi-day horizons,
- positive-skew payoffs,
- the cheapest instruments by cost per unit of volatility,
- breadth across many uncrowded markets,
- one or two information edges from under-used data processed with AI,
- all under one portfolio risk budget, run and monitored by the agent loop.

Each angle on its own is small. Together they give a structure in which a
retail account does not compete where institutions are strongest.

## 3. Principles

The principles are the operating rules for pursuing the sources above. Each
principle avoids a shortcoming or uses an advantage. They are listed in
priority order; when two conflict, the earlier one wins.

**P1. Survive first.** No strategy may risk ruin. Fixed risk per trade or a
volatility target, a hard leverage cap, broker-side stops or a portfolio
drawdown throttle, and a kill-switch on every live system. No martingale or
uncapped grid. Any strategy whose backtest shows a rare loss larger than
several months of gains is treated as a blow-up risk, however smooth its
equity curve looks.
*Avoids:* the behavioural and leverage failures that ruin most retail accounts.

**P2. Beat costs before looking for signals.** Before any idea is tested,
estimate its gross edge per trade against the round-trip cost at our actual
account. Require a gross edge of at least 3 times the cost. Prefer fewer,
longer trades, cheaper instruments and cheaper account types.
*Avoids:* the main reason real effects in this repository fail.

**P3. Go where others are not looking.** Prefer less-crowded markets,
instruments and horizons: crosses and exotics over majors, non-FX CFDs
(metals, energy, indices, agriculture) over EUR/USD, and small-capacity
edges institutions ignore. Do not keep mining intraday price patterns on the
major pairs; that ground is exhausted.
*Uses:* small size and flexibility. *Avoids:* shared, over-mined data.

**P4. Bring new information, not harder mining of old data.** An edge needs
something others lack or underuse: a different dataset (economic-calendar
surprises, positioning, cross-asset signals, our own execution records), a
different instrument universe, or a better-reasoned hypothesis. Use the
hybrid method. Experience and economic reasoning choose the hypothesis, and
data and statistics test it (stage 1 priors, stage 2 tools). Pure data mining
without a reason is allowed only with breadth (many instruments) and
stricter statistics (t > 3).
*Uses:* human experience. *Avoids:* finding luck in shared data.

**P5. Use time as an edge.** Favour horizons from days to weeks, where
patience is rewarded and speed is not. Avoid scalping, news-speed trading and
anything that competes on latency.
*Uses:* no benchmark and no deadline. *Avoids:* the speed disadvantage.

**P6. Get stability from the portfolio, not from one strategy.** No single
strategy is stable. Combine several modest, uncorrelated return streams that
differ in market, horizon and mechanism, and manage risk at portfolio level
(volatility target, caps per strategy and asset class). Target a portfolio
Sharpe of 0.5-1.0 and expect losing years.
*Avoids:* single-strategy fragility.

**P7. Protect and extend the edge we have.** P1/P2 is the only validated
strategy. Keep its drift monitor running, never retune it on data already
seen, and extend it only through fresh validation on new pairs. Do not trade
it away for novelty.

**P8. Treat untouched data as the scarcest resource.** Every test on
historical data uses up some of its credibility. Pre-register every test, keep
a ledger of which data each study touched, test each hypothesis once, and
require forward (paper) evidence before money. Only time creates new data.
*Avoids:* the few-independent-bets problem.

**P9. Promote in small steps.** Idea, then pre-registered test on fresh
data, then a hint or kill, then shadow tracking, then the demo account, then
small live size, then scaling. Each step has a written gate (section 5).
Scale only when live results match the backtest.

**P10. Automate the loop, keep the human as the filter.** Let the research
agent generate, test, document and monitor at volume under the charter's
guardrails. The operator chooses which ideas deserve testing, approves every
promotion, and can veto.
*Uses:* cheap computing and human experience together.

## 4. Where to work next

Ranked by expected value over cost. The letters refer to the sources of profit
in section 2.

| Rank | Programme | Source | Principles | First step |
|---|---|---|---|---|
| 1 | **Diversified slow trend on non-FX CFDs** ([Profile 8 proposal](architecture/profile8-diversified-trend-proposal.md)) | A, C | P3, P5, P6 | Re-run the frozen rule with today's OANDA financing and spreads; go/no-go at net Sharpe 0.3 |
| 2 | **Information others do not process:** CFTC positioning (free, weekly, from 1986), economic surprises against consensus, AI-scored central-bank statements, applied at multi-day horizons | B | P4, P5 | Inventory free sources and history depth; pre-register two or three mechanism-first hypotheses |
| 3 | **Cost check.** For every effect with a positive gross edge, compute the cost at which it breaks even, and compare with available account types (standard spread vs raw spread plus commission) | D, all | P2 | Read-only analysis of existing results |
| 4 | **Less-crowded markets:** FX crosses and exotics and small CFDs, with mechanism-first hypotheses tested once on this fresh data | C | P3, P8 | Download history; pre-register at most a few hypotheses |
| 5 | **P1/P2 on new pairs,** validated on pairs it was not tuned on | A | P7, P8 | Review the existing per-pair parameter studies against this document |
| 6 | **Forward tracking of H-002** (FOMC-day premium) and later hints | D | P8, P9 | A shadow ledger with no orders |
| 7 | **Research-agent loop:** the charter's process, pointed at sources A to C, with the data ledger and hints register as its memory | all | P8, P10 | Map this document onto the agent's priorities |

### 3.1 Not pursued

- Intraday price patterns on the major pairs (P3).
- Any strategy whose gross edge is below 3 times its cost (P2).
- Martingale, uncapped grid and averaging-down systems (P1).
- Retuning P1/P2 or any live system on data already seen (P7, P8).
- Ideas selected by looking at data that will also judge them (P8).

## 5. Promotion gates

| Stage | Gate to move on |
|---|---|
| Idea | A stated mechanism, the instrument universe, a cost estimate meeting P2, and a pre-registration naming the data it will touch |
| Historical test | Passes its pre-registered rule on data not used before (t > 2 for a mechanism-first idea, t > 3 for a mined one), positive on most instruments |
| Hint | Results that fall short go to the [hints register](architecture/research-hints.md) with a frozen confirmation test, or are killed |
| Shadow | At least 3 months or 30 decisions of orderless tracking. Results must sit inside the backtest's expected range. |
| Demo account | Live orders on practice for at least 2 months. Fills, costs and behaviour must match the shadow record. |
| Small live | Starting risk at most a quarter of the target size. The drift monitor is active from the first trade. |
| Scale up | Live results consistent with the backtest over the drift monitor's watch horizon, and explicit operator approval |

## 6. Review

Review this document every six months, or when a principle is contradicted by
evidence. Record each change and its reason below.

| Date | Change | Reason |
|---|---|---|
| 2026-10-01 | First version | Two days of tests showed that most real FX effects fail on cost, and that ideas tested on shared, heavily mined data mostly found luck |
| 2026-10-01 | Added section 2, sources of profit (who pays), and re-ranked the work list by source | Operator asked for strategy at the level of counterparties and arenas, above the operating principles |
| 2026-10-01 | Criteria became screens, not gates. Mechanisms are required for the institutional and payer criteria. Cost is gated per strategy. Risk is sized from stress tests. No summed scores. Added the central question. | External review of the arena model: screening metrics had been used as profitability gates, and judgement had been mixed with evidence |
| 2026-10-01 | Split "reachable and survivable" into "reachable" and "instrument risk"; risk became a gate | Operator asked to rank arenas with the risk of their instruments taken into account |
| 2026-10-01 | Added the thesis and the five-criterion arena score at the top | Operator summarised the strategy as choosing arenas with weak institutions, many payers and little-mined data |
| 2026-10-01 | Added sections 1.3 and 1.4: advantages and shortcomings against institutions, and the competitive map | Operator asked to reason against institutions, not only other retail traders |
| 2026-10-01 | Added section 2.1, strategic angles by dimension (data, arena, counterparty, horizon, payoff shape, cost, portfolio, longevity) | Operator asked for more strategy in the style of the "data others lack / markets others avoid / non-profit counterparties" example |
