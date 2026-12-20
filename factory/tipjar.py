"""Chai kwa Dreams (v4.0): an optional tip jar, never a paywall.

Nothing here locks a feature. Tips are on the honour system: "I've tipped" just stores a local flag
that shows a Supporter badge and unlocks two cosmetic themes. Reminders appear only at good moments
(after something useful happened), not before day 15 of use, at most once every 30 days, and
"Not now" / "I've tipped" quiet them.

Payment details live in TIP_CONFIG so every shared copy (which updates from the public code repo)
shows the developer's details. Empty values simply hide that payment option.
"""
from __future__ import annotations

import datetime as dt
import random
import time

# The developer fills these in. Empty = that option is hidden.
TIP_CONFIG = {
    "pay_link": "",          # hosted checkout (e.g. IntaSend payment link): user types phone, gets the M-Pesa prompt
    "mpesa_till": "",        # Buy Goods till number
    "mpesa_paybill": "9188111",  # Paybill business number
    "mpesa_account": "123002",   # account number for the paybill
    "mpesa_phone": "",       # Send Money number, shown as written (optional)
    "mpesa_name": "Dreams",  # name M-Pesa shows on confirmation
    "card_url": "",          # Buy Me a Coffee / Ko-fi / PayPal link for consultants abroad
}

# Shown in dollars, paid in shillings via M-Pesa (Kenya first). Approximate rate; update when it drifts.
AMOUNTS_USD = [1, 2, 4, 8]
DEFAULT_USD = 2
KES_PER_USD = 129

FIRST_DAYS = 3             # v4.1: no pop-up before this many days of use (was 15)
GAP_DAYS = 7               # v4.1: at most one event pop-up a week besides Friday; other moments get a slim strip
SNOOZE_TIPPED_DAYS = 7     # v4.1: "I've tipped" quiets pop-ups for a week (was 90)
QUICK_KES = [5, 10, 20, 30, 50]  # one-tap amounts on pop-ups, matched to the moment

# ---------------------------------------------------------------------------
# 100+ sayings: Kenyan English with Swahili/Sheng, playful, never guilt-tripping.
# ---------------------------------------------------------------------------
SAYINGS = [
    "Boss, uko na chai? Hii si ile ya traffic, hii ni ya developer. ☕",
    "Hakuna matata, hakuna paywall. Lakini chai kidogo haiumi mtu. ☕",
    "Alpha imepita checks zote. Dreams anasema: wagwan! Na chai je? 😄",
    "Sharpe yako iko juu kuliko bei ya unga. Tusherehekee na chai ya $2? ☕",
    "Mambo vipi? Factory imekufanyia kazi usiku mzima. Developer amekunywa maji tu. 💧",
    "Si lazima, si deni, si fine. Ni chai tu ya kusema asante. 🙏",
    "Hii app haijawahi kukudecommission. Rudisha favour? 😉",
    "Pole pole ndio mwendo. Lakini chai ya haraka haina shida. ☕",
    "Your alphas are working overtime. The developer's coffee budget is in drawdown. 📉☕",
    "Ukiona vyaelea, vimeundwa. Hii app iliundwa na Dreams. Chai kidogo? ☕",
    "Haba na haba hujaza kibaba. Hata $1 ni support. 🙌",
    "Bro, simulations zimeenda poa. Si unipe kitu kidogo ya chai? 😄",
    "Usijali, app haitafunga. Hii ni appreciation tu, si deni. ☕",
    "Uko fiti leo! Passers wamejaa. Dreams anaomba chai moja tu. ☕",
    "Kama umeokolewa masaa ya copy-paste, chai ya $2 ni bei ya bure. ⏱️",
    "Wewe ni consultant wa ukweli. Na consultants wa ukweli hununua chai. 😎",
    "Hii ni ile message ya 'nimekuona'. Nimekuona ukisubmit. Chai? 👀☕",
    "Sasa hii ni Sharpe gani hii! Tusherehekee kidogo? 🎉",
    "M-Pesa iko hapo tu, haiumi. Chai ya developer: hiari kabisa. ☕",
    "Unga, stima, data bundles... developer pia anahitaji chai. ☕",
    "Haraka haraka haina baraka, lakini tip ya haraka ina baraka. 😄",
    "Asante ya punda ni teke. Asante ya consultant ni chai. ☕",
    "Dreams hakulala ili wewe ulale ukisimulate. Chai ya macho? 😴☕",
    "Your fitness is above 1. The developer's fitness depends on chai. 💪☕",
    "Prod correlation below 0.7, gratitude above 0. Perfect combo. ☕",
    "Hakuna kitu kinaitwa free lunch... lakini hii app ni free. Chai je? 😉",
    "Ukipata Genius level, kumbuka Dreams. Ukikosa, kumbuka chai pia. 😂",
    "Hii si M-Pesa reversal scam, ni chai halali ya developer. 😄",
    "Factory imefanya kazi ya interns watatu. Interns hulipwa chai at least. ☕",
    "Kama alpha yako imepita IS ladder, hiyo ni sababu ya kusherehekea. 🪜🎉",
    "Pesa ni makaratasi, lakini chai ni maisha. ☕",
    "Bwana/Bibi Consultant, mchango wako unakaribishwa. Hakuna pressure. 🙏",
    "Tip ya $2: bei ya chapati mbili na chai. Developer atashukuru. 🫓☕",
    "Kama hii app ingekuwa matatu, ungekuwa umeshalipa fare. 🚐😄",
    "Usiseme asante kwa mdomo tu. Sema na M-Pesa. 😂☕",
    "Your Sharpe is smiling. Make the developer smile too? 😊",
    "Wewe ndio sababu Dreams anaendelea kuupdate hii app. Asante! 💙",
    "Kazi safi! Alpha zako ziko kwa mstari. Chai ya kusherehekea? ☕",
    "Simulation zimeisha. Kitu kidogo kwa jamaa wa code? 💻☕",
    "Hata Safaricom hutuma 'Fuliza?'. Sisi tunauliza 'Chai?'. 😄",
    "Si wewe tu unapenda pesa ikiingia. Developer pia. 😂",
    "This message is sponsored by nobody. That's why we ask for chai. ☕",
    "Ukipenda app, tip. Usipopenda, tuambie tuirekebishe. Bado marafiki. 🤝",
    "No lockout, no drama. Just a cup of chai for Dreams if you feel like it. ☕",
    "Maisha ni mafupi, alpha zisizo na turnover control ni fupi zaidi. Chai? 😄",
    "Dreams ana-code kwa Nairobi, kwa jam ya Thika Road. Mtumie chai ya safari. 🚗☕",
    "Umesave masaa leo. Masaa ni pesa. Pesa kidogo ni chai. ⏰",
    "Kama Sharpe yako ingekuwa mtu, ingekuambia 'tip developer'. 😄",
    "Ni Ijumaa? Ni Jumatatu? Haijalishi. Chai haina siku. ☕",
    "Hii app haitaki deposit, haitaki KRA PIN. Inataka tu love. 💙",
    "Wazee wa research, mambo! Chai ya kuendeleza project iko wapi? ☕",
    "Factory: imefanya. Wewe: umefaidika. Dreams: anasubiri chai kwa matumaini. 🥹",
    "Usiwe kama yule rafiki anasema 'nitakutumia' halafu ghost. 👻☕",
    "Tip ni kama alpha nzuri: ndogo, consistent, na inaleta furaha. 📈",
    "Hapa hakuna tender, hakuna 10%. Chai ya hiari tu. 😄",
    "Kama umepata passer leo, hiyo ni sign. Sign ya chai. ✨☕",
    "Developer anakula githeri na kuandika code yako. Ongeza nyama? 🍲",
    "Una alpha ziko 'Ready to submit'? Dreams yuko 'Ready to receive chai'. 😂",
    "Kidogo kidogo, mwisho wa siku tunajenga app bora pamoja. 🧱",
    "Cheers kwa research! Chai kwa developer! ☕🥂",
    "Your pyramid count went up. Developer's chai count went down. Balance it? 🔺☕",
    "App imekusaidia? Thibitisha kwa chai. Haijakusaidia? Tuambie kwa Requests. 📝",
    "Hii si bill. Ni wink. 😉☕",
    "Uko sure hutaki kunisupport? Sawa tu, bado nakupenda. 💙",
    "Chai ya $1: 'Asante'. Ya $2: 'Asante sana'. Ya $8: 'Wewe ni legend!' 🏆",
    "Kila tip inalipa server, AI, na kahawa ya kesho asubuhi. ☁️☕",
    "Developer pia ana target, kama wewe na Sharpe 1.58. 😄",
    "Unajua ile feeling alpha ikipita? Dreams anapata hiyo feeling ukitip. 🥳",
    "Mpaka hapa, app imekufanyia simulations nyingi bila kuchoka. Chai ya kuchoka? 😅",
    "Twende kazi! Lakini kwanza... chai. ☕",
    "Hii app iko free kama hewa ya Ngong Hills. Lakini hewa haiandiki code. 🏔️",
    "Hata Kipchoge hupewa maji njiani. Developer pia apewe chai. 🏃‍♂️☕",
    "Shukran! Hata kama hutatip, umetumia app. Hiyo ni support pia. 🙏",
    "Tip yako inaonekana kwa dashboard ya furaha ya developer. 📊😊",
    "Kama umepata Genius level mwezi huu, chai ni lazima... just kidding, ni hiari. 😂",
    "Dreams hasemi mengi, anasema 'chai?' tu. ☕",
    "Akili ni nywele, kila mtu ana zake. Lakini chai ni ya wote. ☕",
    "Mgeni njoo, mwenyeji apone. Wewe ni mgeni wa app, Dreams ni mwenyeji. 🏡",
    "Maji yakimwagika hayazoleki, lakini chai ikitumwa inafika. ☕",
    "Simu iko mkononi, M-Pesa iko simuni, chai iko mbali na kidole moja. ☝️",
    "Hakuna haja ya ku-negotiate. $2 ni bei ya kirafiki. 🤝",
    "Your drawdown is low. Your generosity can be high. 📉➡️📈",
    "Kama hii app ingekuwa alpha, ingekuwa na Sharpe ya 10. Unakubali? 😄",
    "Tip haina turnover limit. Hata moja kwa mwaka ni sawa. 🔁",
    "Kwa wale wako diaspora: card link iko hapo pia. Chai ni global. 🌍☕",
    "Developer anasema: 'Ukinipea chai, nitakuongezea features.' 🛠️",
    "Hakuna stress. App iko yako, chai ni bonus. 🎁",
    "Wagwan! Research yako ni moto! Hiyo ni effort ya ukweli. ☕",
    "Factory imemaliza batch. Developer anamaliza chai ya mwisho. Refill? ☕",
    "Wewe ni mmoja wa wale wachache wanaosoma hii message. Uko special. ✨",
    "Si kila siku tunauliza. Leo tu, kwa sababu umepata passers. 🎯",
    "Chai yako itakumbukwa kwa commit message inayofuata. 😄",
    "Hii ni reminder ya kirafiki, si ya bank. 🏦❌",
    "Kama umetip tayari, asante sana! Bonyeza 'Nimeshatuma' na tutanyamaza. 🤫",
    "Unaweza kusema 'Not now'. Tutaheshimu. Lakini chai iko ready. ☕",
    "Sharpe ya juu, roho safi, chai tamu. Life is good. 🌞",
    "Developer pia ni consultant. Anajua struggle. Chai ni solidarity. ✊",
    "Ukituma chai, utapata Supporter badge. Itang'aa kama Sharpe yako. ⭐",
    "Supporters wanapata themes mbili za siri. Shh... 🤫🎨",
    "Usisahau: app hii itaendelea kuwa free. Chai ni ya kuweka mafuta kwa engine. ⛽",
    "Leo ni siku nzuri ya kuwa generous. Kesho pia. 😄",
    "Kama alpha imefail, chai haitasaidia... lakini itafanya Dreams afanye app bora. 🔧",
    "Gari ya research inaenda mbele. Developer ndio mechanic. 🔧☕",
    "Hii app ni Made in Kenya. 🇰🇪 Support local!",
]

# Short thank-you lines shown after "I've tipped".
THANKS = [
    "Asante sana! Wewe ni legend. ⭐",
    "Umeweza! Dreams anakushukuru kutoka moyoni. 💙",
    "Supporter badge imewashwa. Uko kwa wall of fame ya moyo wa developer. 🏆",
    "Chai imefika! Features zingine zinakuja. 🛠️",
    "Barikiwa! Research yako iwe na Sharpe ya juu daima. 📈",
]

# ---------------------------------------------------------------------------
# "Check this out": research ideas as concepts + operator shapes. Never field IDs or
# copied documentation, just public-domain economics and how one might express it.
# ---------------------------------------------------------------------------
IDEAS = [
    ("Revisions, not levels", "Markets price the level of an analyst estimate fast but the direction of its changes slowly.",
     "ts_delta of an estimate over 20-60 days, ranked, then ts_decay_linear to calm turnover."),
    ("Surprise vs own history", "A number is only news relative to what this company usually reports.",
     "ts_zscore(metric, 120) so each stock is compared with itself, not with its industry."),
    ("Quality that is improving", "Investors reward firms whose profitability is rising more than firms that are merely profitable.",
     "ts_rank of a profitability ratio over 252 days, group_neutralize by industry."),
    ("Consistency beats size", "Steady small improvements are more credible than one big jump.",
     "ts_ir(change, 60): mean change divided by its volatility."),
    ("Distance from own peak", "Anchoring: people judge a metric against its recent high.",
     "ts_max_diff(metric, 252) or ts_scale(metric, 252) to place today inside its own range."),
    ("Fresh information only", "Stale data carries no edge; trade only when something changed.",
     "trade_when(days_from_last_change(x) < 5, signal, -1) keeps the old position otherwise."),
    ("Disagreement is risk", "When forecasters disagree, the stock often underperforms (Diether, Malloy, Scherbina 2002).",
     "Dispersion of estimates over their mean, ranked and negated."),
    ("Attention-weighted signal", "A signal matters more when people are paying attention.",
     "rank(signal) * rank(attention proxy), with a trade_when gate on unusual attention."),
    ("Residual, not raw", "Strip what a well-known factor already explains and keep the remainder.",
     "ts_regression(y, x, 120, rettype=0) gives the residual of y after x."),
    ("Conditional sort", "A signal can work inside size or value buckets but not across them.",
     "group_rank(signal, densify(bucket(rank(control), range='0,1,0.2'))) ."),
    ("Slow down a fast signal", "Fitness rises when turnover falls without killing returns.",
     "ts_decay_linear(signal, 10) or hump(signal, 0.01): same idea, fewer trades."),
    ("Industry-level view", "Some effects live between industries, not within them (helps the Cluster Test).",
     "rank(group_sum(x, industry) / group_count(x, industry))."),
    ("Momentum of fundamentals", "Earnings momentum is more persistent than price momentum.",
     "ts_mean of quarterly growth over 2-4 reports, ranked."),
    ("Accruals bite", "Earnings made of accruals rather than cash tend to reverse (Sloan 1996).",
     "Rank of (earnings minus cash flow) scaled by assets, negated."),
    ("Asset growth drag", "Firms that grow assets fast tend to underperform afterwards (Cooper, Gulen, Schill 2008).",
     "ts_delta of total assets over 252 days divided by its level, ranked and negated."),
    ("Short interest as a crowd", "Heavy short interest predicts weak returns, especially when lending is tight.",
     "Rank of short-interest ratio, negated, gated on rising borrow demand."),
    ("Lottery aversion", "Stocks with extreme recent jumps are overpriced by lottery-seeking investors (Bali, Cakici, Whitelaw 2011).",
     "Negated rank of ts_max of daily returns over 20 days."),
    ("Low volatility anomaly", "Calmer stocks earn more per unit of risk than the CAPM suggests.",
     "Negated rank of ts_std_dev(returns, 60), neutralized by industry."),
    ("Earnings drift", "Prices keep moving after an earnings surprise for weeks (post-earnings drift).",
     "Standardized surprise held with ts_decay_linear for 20-60 days after the event."),
    ("Insider-like confidence", "Management actions (buybacks, guidance raises) say more than words.",
     "Event flag times direction, decayed, ranked within industry."),
    ("News tone shift", "A change in tone matters more than the tone itself.",
     "ts_delta(sentiment, 20) ranked, with ts_backfill for sparse days."),
    ("Supply chain spillover", "News at a customer reaches the supplier with a lag.",
     "Lagged signal of linked firms, aggregated with group_mean over the link group."),
    ("Seasonality of the calendar", "Some stocks repeat the same month every year (Heston and Sadka 2008).",
     "Average of the same calendar month's return over past years."),
    ("Volume confirms", "A price move on heavy volume carries more information than one on light volume.",
     "rank(return) * rank(volume / ts_mean(volume, 20)), sign checked both ways."),
    ("Mean-reverting spread", "Two related numbers drift apart and come back.",
     "ts_zscore(a - b, 60), negated, with a trade_when on extreme values."),
    ("Analyst coverage gap", "Lightly covered stocks react slower to news, so signals last longer there.",
     "Interact the signal with negated rank of the number of estimates."),
    ("Profitability, Novy-Marx style", "Gross profit to assets predicts returns as well as value does.",
     "rank(gross profit / assets), industry-neutral, slow decay."),
    ("Value that is getting cheaper", "Cheapness plus improving fundamentals beats cheapness alone.",
     "rank(value) + rank(ts_delta(quality, 120)) on a common scale."),
    ("Recency of the extreme", "How long ago a metric peaked tells you about its trend.",
     "ts_arg_max(metric, 252): small = fresh peak, large = fading."),
    ("Kurtosis as warning", "A fat-tailed history flags jump risk the average hides.",
     "Negated rank of ts_kurtosis of residual returns over 120 days."),
    ("Size of the last update", "The latest revision alone often carries the news.",
     "x - last_diff_value(x, 60), ranked."),
    ("Rank, then shape", "Convexity on a ranked signal concentrates bets where conviction is high.",
     "signed_power(rank(signal) - 0.5, 2): more weight in the tails."),
    ("Trim the middle", "Weak signals near zero mostly add turnover.",
     "Zero out the middle band after zscore so only strong views trade."),
    ("Group-relative momentum", "A stock beating its own industry is different from the industry rallying.",
     "group_neutralize(ts_delta(close, 60) / ts_delay(close, 60), industry)."),
    ("Liquidity drought", "Falling trading activity often precedes weak returns.",
     "Negated rank of ts_delta of average volume over 60 days."),
    ("Debt matters in stress", "Leverage hurts most when credit conditions tighten.",
     "rank(leverage) gated by a market-wide stress proxy, negated."),
    ("Dividend signals", "Dividend increases signal management confidence.",
     "ts_delta of dividend per share over 252 days, positive only, ranked."),
    ("Beta compression", "High-beta stocks are often overpriced (Frazzini and Pedersen 2014).",
     "Negated rank of a rolling beta, neutralized by country."),
    ("Estimate up, price flat", "When forecasts rise but the price hasn't moved, the price tends to catch up.",
     "rank(estimate change) - rank(price change), same window."),
    ("Analyst herd exit", "When analysts stop covering, bad news often follows.",
     "Negated ts_delta of coverage count over 120 days."),
    ("Calm before the news", "Implied uncertainty that falls before an event hints at the outcome.",
     "ts_delta of an uncertainty proxy ahead of the event window."),
    ("Two horizons agree", "Short and long views pointing the same way give a stronger signal.",
     "rank(short-horizon signal) * rank(long-horizon signal)."),
    ("Second derivative", "Acceleration often leads the level.",
     "ts_delta(ts_delta(metric, 20), 20), ranked."),
    ("Ownership breadth", "More funds holding a stock means rising demand (Chen, Hong, Stein 2002).",
     "ts_delta of the number of institutional holders, ranked."),
    ("Crowded trade unwind", "Signals everyone runs decay fastest. Check prod correlation early.",
     "Prefer less-used data; residualize against the common version with ts_regression."),
    ("Earnings quality filter", "Gate a good signal on companies whose earnings are backed by cash.",
     "trade_when(rank(cash flow / earnings) > 0.5, signal, -1)."),
    ("Event decay", "An event's effect fades; weight it by recency.",
     "ts_decay_linear(event_flag * direction, 20)."),
    ("Stability is quality", "Stable margins signal a durable business.",
     "Negated rank of ts_std_dev(margin, 8 quarters)."),
    ("Cross-region check", "An idea that works in one region and nowhere else is often noise.",
     "Run the same expression in two regions before tuning anything."),
    ("Last two years first", "The recent 2-year Sharpe predicts survival better than the full-period Sharpe.",
     "Judge every variant on its last-2-year Sharpe before its headline number."),
    ("Fewer knobs, longer life", "Each extra parameter you tune adds overfitting risk.",
     "Use round lookbacks (20, 60, 120, 252) and stop after 3-4 variants of one idea."),
    ("Sign test, then build", "Check direction with the simplest version before adding operators.",
     "rank(field) first; only if it's clearly positive or negative, add the time-series layer."),
    ("Coverage before cleverness", "A field covering 30% of stocks makes a concentrated, fragile alpha.",
     "ts_backfill sparse fields and check coverage before building on them."),
    ("Neutralize for the right reason", "Industry neutralization removes industry bets, but also the Cluster Test structure.",
     "Try country-only neutralization when the cluster score matters."),
    ("Price relative to fundamentals", "Price running ahead of fundamentals tends to come back.",
     "rank(ts_delta(close, 120)) - rank(ts_delta(fundamental, 120)), negated."),
    ("Weekend and holiday effect", "Information released on Fridays is absorbed more slowly (DellaVigna and Pollet 2009).",
     "Interact the event signal with a Friday-announcement flag."),
    ("Lead-lag by size", "Big firms move first, small peers in the same industry follow.",
     "group_mean of large-cap returns in the industry, lagged one day, for small caps."),
    ("Signal-to-noise gate", "Trade only when the signal is strong relative to its history.",
     "trade_when(abs(ts_zscore(signal, 60)) > 1, signal, -1)."),
    ("Mix datasets on purpose", "Combine legs that explain one effect from two angles, not two copies of the same data.",
     "rank(leg A) + rank(leg B) only if each works alone and they aren't 0.7 correlated."),
    ("Simple wins ties", "BRAIN's tie-breakers reward fewer operators and fields per alpha.",
     "If two versions score alike, keep the one with fewer operators."),
]

# Feel-good extras (cosmetic only).
SUPPORTER_THEMES = {
    "Safari Gold": dict(base="#14100A", accent="#E2B04A", glow2="#C7782E", glow4="#7FBF6A", ink="#F6EEDC",
                        note="Supporter theme: savannah gold at dusk. Asante for the chai!"),
    "Nairobi Night": dict(base="#070D1A", accent="#4FD1A5", glow2="#E05A5A", glow4="#F2C14E", ink="#E8F1F5",
                          note="Supporter theme: city lights in flag colours. Asante for the chai!"),
}

PROMISES = [
    ("Your login stays here", "Your BRAIN password lives in your computer's own vault. It never goes to the developer."),
    ("Your alphas stay yours", "Expressions and results stay on your machine. Sharing is off unless you press Share."),
    ("Nothing submits by itself", "Every submission is your own click, with your typed confirmation."),
    ("No lock, ever", "Tips are optional. Every feature works the same with or without one."),
]

MILESTONES = [(50, "50 simulations! Umeanza vizuri. 🚀"), (500, "500 simulations! Wewe ni research machine. ⚙️"),
              (2000, "2,000 simulations! Hiyo ni kazi ya mwezi mzima ya interns. 🏭"),
              (10000, "10,000 simulations! Legend status. 🏆")]


# ---------------------------------------------------------------------------
# logic (pure; app.py passes kv getters/setters so tests don't need the database)
# ---------------------------------------------------------------------------
def today_index(n: int, day: dt.date | None = None, salt: int = 0) -> int:
    d = day or dt.date.today()
    return (d.toordinal() + salt) % n if n else 0


def saying(rng: random.Random | None = None) -> str:
    return (rng or random).choice(SAYINGS)


def idea_of_the_day(day: dt.date | None = None) -> tuple[str, str, str]:
    return IDEAS[today_index(len(IDEAS), day, salt=7)]


def kes(usd: float, rate: float | None = None) -> int:
    """Dollars to shillings, rounded to the nearest 10 bob (easy to type on M-Pesa)."""
    return int(round(usd * (rate or KES_PER_USD) / 10.0)) * 10


def has_payment() -> bool:
    c = TIP_CONFIG
    return any(c.get(k) for k in ("pay_link", "mpesa_till", "mpesa_paybill", "mpesa_phone", "card_url"))


def state(kv_get) -> dict:
    s = kv_get("tipjar", None) or {}
    s.setdefault("first_use", time.time())
    s.setdefault("last_prompt", 0.0)
    s.setdefault("tipped_at", 0.0)
    s.setdefault("snooze_until", 0.0)
    s.setdefault("milestones", [])
    return s


def is_supporter(s: dict) -> bool:
    return bool(s.get("tipped_at"))


def should_remind(s: dict, now: float | None = None, good_moment: bool = True) -> bool:
    """Only at a good moment, after FIRST_DAYS of use, at most once per GAP_DAYS, and not while snoozed."""
    now = now or time.time()
    if not good_moment:
        return False
    if now - s.get("first_use", now) < FIRST_DAYS * 86400:
        return False
    if now < s.get("snooze_until", 0):
        return False
    return now - s.get("last_prompt", 0) >= GAP_DAYS * 86400


def mark_prompted(s: dict, now: float | None = None) -> dict:
    s["last_prompt"] = now or time.time()
    return s


def mark_not_now(s: dict, now: float | None = None) -> dict:
    now = now or time.time()
    s["last_prompt"] = now
    s["snooze_until"] = now + GAP_DAYS * 86400
    return s


def mark_tipped(s: dict, now: float | None = None) -> dict:
    now = now or time.time()
    s["tipped_at"] = now
    s["last_prompt"] = now
    s["snooze_until"] = now + SNOOZE_TIPPED_DAYS * 86400
    return s


def new_milestone(s: dict, sims_done: int) -> str:
    """Celebration text for the highest milestone just reached (once each)."""
    hit = ""
    for n, text in MILESTONES:
        if sims_done >= n and n not in s["milestones"]:
            s["milestones"].append(n)
            hit = text
    return hit


# ---------------------------------------------------------------------------
# v4.1: moments. Each moment has its own amount (KES 5-50) and sayings that fit what just happened.
# {n} = count, {sh} = Sharpe. The button under each reads "Toa KES <amount> ☕" and opens the Toa chai page.
# ---------------------------------------------------------------------------
MOMENTS = {
    "batch_done": (10, [
        "{n} sims zimeisha, hakuna jasho. Factory imefanya kazi, wewe ulikuwa unakunywa chai? 😂",
        "Batch imeisha! {n} results fresh kama mandazi ya asubuhi. Toa kumi tu. ☕",
        "{n} simulations done while you relaxed. Hiyo ni overtime ya bure. Kumi kwa developer? 😄",
        "Results ziko tayari. Server haikulala, developer pia. KES 10 inatosha kusema asante. 🙏",
        "Wagwan! {n} alphas zimetoka kwa oven. Chai ya kumi bob kwa baker? 🍞",
    ]),
    "best_sharpe": (50, [
        "Sharpe {sh}! Hiyo ni rekodi yako mpya. Mbuzi ichinjwe... ama tuanze na chai ya 50? 🐐☕",
        "New best Sharpe: {sh}. Kwa kweli wewe ni quant wa ukweli. Developer anasema hongera, chai je? 😎",
        "Sharpe {sh} imeingia! Hata BRAIN imeshtuka. KES 50 ya kusherehekea? 🎉",
        "Rekodi mpya, {sh}! Hii si bahati, ni kazi. Toa hamsini, tuendelee kupush. 🚀",
        "Wagwan legend! Sharpe {sh}. Hiyo ni ya kuandika kwa CV. Chai ya hamsini kwa team? ☕",
    ]),
    "new_pass": (20, [
        "{n} alpha zimepita sim gates zote! Kazi safi. KES 20 kwa developer? 😄",
        "Imepita! {n} passer(s) fresh. Hata mama mboga angefurahi. Toa ishirini? 🥬",
        "Green kila mahali: {n} alpha(s) zimepita. Ishirini bob ya chai, si mbaya? ☕",
        "{n} new passer(s). Si kila siku! Sherehekea na chai ya 20. 🎊",
    ]),
    "ready": (30, [
        "{n} alpha(s) ziko tayari ku-submit. Payday energy! Thelathini kwa developer? 💸",
        "Ready to submit: {n}. Genius points zinakuja. KES 30 ya kusema asante? 🧠",
        "{n} ziko kwa list ya submit. Hiyo ni progress ya ukweli. Toa thelathini, boss. ☕",
    ]),
    "milestone": (20, [
        "{n} simulations jumla! Hiyo ni milestone. Ishirini ya chai kusherehekea? 🏁",
        "Umefika {n} sims. Factory iko moto! KES 20 kwa fuel? 🔥",
    ]),
    "friday": (20, [
        "Ni Ijumaa! Weekend iko karibu, na alphas zako ziko kazini. Toa chai ya 20? 🎉",
        "Friday vibes 😎 Wiki imeisha poa? Chai ya Ijumaa kwa developer, any amount inakaribishwa.",
        "TGIF! Wiki nzima factory imekuchapia kazi. Ishirini tu, ama zaidi kama roho inasema. ☕",
        "Ijumaa ni ya kusherehekea. Mtu wa chai yuko hapa, ukona chai? 😂",
        "Weekend loading... ⏳ Kabla uende, chai ya Ijumaa kwa Dreams? Any amount is welcome.",
    ]),
    "browse": (5, [
        "Hata tano bob ni chai! ☕ Any amount is welcome.",
        "Mambo vipi? Tano tu, developer atafurahi. 😄",
    ]),
}


def moment(kind: str, n: int = 0, sh: float | None = None, rng: random.Random | None = None) -> tuple[str, int]:
    """(text, suggested KES amount) for a moment."""
    amt, lines = MOMENTS.get(kind, MOMENTS["browse"])
    text = (rng or random).choice(lines)
    return text.format(n=n, sh=f"{sh:.2f}" if isinstance(sh, (int, float)) else "?"), amt


def friday_slot(week_key: str, seed: str = "") -> int:
    """Minute of the day (9:00-19:59) the Friday pop-up appears this week; different every week and per copy."""
    r = random.Random(f"{week_key}|{seed}")
    return r.randint(9 * 60, 19 * 60 + 59)


def week_key(day: dt.date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def friday_due(s: dict, now: dt.datetime | None = None, seed: str = "") -> bool:
    """True once each Friday, after this week's random time, once the copy is FIRST_DAYS old,
    unless the person tipped in the last SNOOZE_TIPPED_DAYS."""
    now = now or dt.datetime.now()
    ts = now.timestamp()
    if now.weekday() != 4:
        return False
    if ts - s.get("first_use", ts) < FIRST_DAYS * 86400:
        return False
    if ts - s.get("tipped_at", 0) < SNOOZE_TIPPED_DAYS * 86400:
        return False
    wk = week_key(now.date())
    if s.get("friday_shown") == wk:
        return False
    return now.hour * 60 + now.minute >= friday_slot(wk, seed)


def mark_friday(s: dict, now: dt.datetime | None = None) -> dict:
    s["friday_shown"] = week_key((now or dt.datetime.now()).date())
    s["last_prompt"] = (now or dt.datetime.now()).timestamp()
    return s


def detect_moment(s: dict, done: int, best_sharpe: float | None, passers: int) -> tuple[str, int, float | None]:
    """Compare what the app has now with what the tip jar saw last time; returns the biggest new moment
    ("", 0, None if nothing new) and updates the seen values in s. The first call only records a baseline."""
    seen = s.get("seen")
    s["seen"] = {"done": done, "best": best_sharpe, "pass": passers}
    if not seen:
        return "", 0, None
    if best_sharpe is not None and seen.get("best") is not None and best_sharpe > float(seen["best"]) + 1e-9:
        return "best_sharpe", 0, best_sharpe
    if passers > (seen.get("pass") or 0):
        return "new_pass", passers - (seen.get("pass") or 0), None
    if done - (seen.get("done") or 0) >= 4:
        return "batch_done", done - (seen.get("done") or 0), None
    return "", 0, None


POPUP_KINDS = ("best_sharpe", "ready")   # only big moments may open a pop-up; the rest get the slim strip
STRIP_GAP_HOURS = 6                      # at most one strip every few hours


def quiet(s: dict, now: float | None = None) -> bool:
    """Tipped recently or the copy is brand new: no pop-ups and no strips."""
    now = now or time.time()
    return (now - s.get("first_use", now) < FIRST_DAYS * 86400
            or now - s.get("tipped_at", 0) < SNOOZE_TIPPED_DAYS * 86400)


def strip_ok(s: dict, now: float | None = None) -> bool:
    now = now or time.time()
    return not quiet(s, now) and now - s.get("last_strip", 0) >= STRIP_GAP_HOURS * 3600


def popup_ok(s: dict, now: float | None = None, kind: str = "best_sharpe") -> bool:
    """An event pop-up (modal) is allowed: a big moment, copy FIRST_DAYS old, none in the last GAP_DAYS,
    not just tipped."""
    now = now or time.time()
    if kind not in POPUP_KINDS:
        return False
    if now - s.get("first_use", now) < FIRST_DAYS * 86400:
        return False
    if now - s.get("tipped_at", 0) < SNOOZE_TIPPED_DAYS * 86400:
        return False
    return now - s.get("last_prompt", 0) >= GAP_DAYS * 86400
