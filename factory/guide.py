"""The in-app handbook: everything a new consultant needs, without outside help."""
from __future__ import annotations

GUIDE: list[tuple[str, str]] = [
    ("1 · Install and start", """
**Windows**

1. Unzip the folder somewhere you keep files (for example `Documents\\Alpha Factory`). Not inside Downloads' zip view.
2. Double-click **start.bat**. The first start checks your computer and installs what's missing (Python and the
   app's packages). It takes 2 to 5 minutes once; after that it opens in seconds.
3. Your browser opens at **http://localhost:8501**. Keep the black window open while you work: closing it stops
   the app. Sims already sent to BRAIN keep running on BRAIN's servers either way.
4. An **Alpha Factory** icon appears on your desktop and in the Start menu. From then on, double-click it: it starts
   the engine (minimised) and opens the app in its own window, like any desktop program.

**Updates** install themselves: every copy checks for a new version every 15 minutes, installs it and restarts, keeping
your queue, results and settings (running sims resume). Switch this off or update by hand under System → Setup →
App updates.
"""),
    ("2 · Sign in to BRAIN", """
1. Open **Connect** (left menu, System).
2. Enter your BRAIN email and password. Tick **Remember** to keep them in Windows Credential Manager (never in a file).
3. If your account uses the face check, press **Open face check**, finish it in the browser tab that opens, then
   press **I finished the face check**.
4. A session lasts up to 4 hours. When it ends, runs pause and Connect shows the face-check button again. Nothing is lost.

Don't press Sign in repeatedly after a wrong password: BRAIN can lock the account.
"""),
    ("3 · AI (built in, free)", """
AI works out of the box: the round **Ask anything** button, the Ask AI page, AI-written PowerPool ideas and the SPC
test run all use the **built-in free AI** (no account, no key). It runs open-weight models through free public
services, so it can be slow or busy at times and may log questions: don't paste alpha code you want private.

For sharper, private answers, add your own key (optional):

1. Open **AI settings**. Pick a provider: the form fills in its web address for you.
2. Create a key on the provider's page (the directory on that page has the links), paste it, press **Save key**.
   Keys are stored in Windows Credential Manager.
3. Press **Load models**, choose one, press **Test**.

**Free to start**: Google AI Studio (Gemini), OpenRouter (free models), Groq, NVIDIA, Mistral's experiment tier.
**Paid, strongest**: Anthropic (Claude), OpenAI, DeepSeek, OpenRouter credits.
A Claude Pro or ChatGPT Plus subscription is not an API key: those plans can't be connected here.

Free tiers may log your prompts. Don't paste alpha expressions you plan to submit into a free tier.
"""),
    ("4 · Your first batch", """
Pick one route:

- **Factory**: type a dataset ID, load its fields, say what each field means (signal, scale, gate, risk), tick 2 or 3
  ideas, press Queue. Best when you know the dataset.
- **Template sweep**: paste an alpha with **x** where a field goes, give a dataset ID, and the app tries every
  suitable field from that dataset. Best for "this shape works, which field works best?"
- **PowerPool**: one dataset in, 50 simple Power Pool alphas out (up to 500), each with the description BRAIN needs.
- **Import**: paste alphas from Claude, ChatGPT or a colleague (code blocks or JSON Lines).

Then open **Run** and press **Start**. Results arrive on **Results** as each sim finishes.
Start with 20 to 50 sims, look at what passed, then spend more on the ideas that work.
"""),
    ("5 · Reading results", """
Each row shows Sharpe, Fitness, Turnover, Returns, Drawdown, Margin and the platform checks.

- **Green / PASS**: clears every gate BRAIN checks in-sample. **PASS\\***: a check is still pending (often correlation).
- **Red / FAIL**: the failing checks are listed. Common ones:
  - *LOW_SHARPE / LOW_FITNESS*: the idea is weak or too noisy. Try a different lookback or a smoother version.
  - *HIGH_TURNOVER*: add decay, use a longer lookback, or ts_decay_linear.
  - *LOW_SUB_UNIVERSE_SHARPE*: the edge lives in small names. Test a larger universe or Max Trade ON.
  - *CONCENTRATED_WEIGHT*: add truncation or rank the signal.
  - *SELF/PROD_CORRELATION*: too close to an existing alpha. A new idea or dataset fixes it; tweaks rarely do.
- **2Y Sharpe**: the last two years. Recent stability matters more than the headline number.
- **Robustness pack** (on each result): re-runs the alpha with changed decay, truncation, neutralization, universe and
  lookbacks. A real signal survives most of them; an overfit one collapses.
"""),
    ("6 · Submitting robust alphas", """
Submitting is always manual, on the **Submit** page, and needs you to type the alpha ID.

Before you submit:
1. Run **Check** to get self- and production-correlation (Insights → Correlation screen does several at once).
2. Look at the 2-year Sharpe and the Robustness pack. Prefer alphas that hold up across settings.
3. Ask: would this make sense to someone who never saw the backtest? If the story is "it fit the data", skip it.
4. Mind daily limits: 4 alphas and 1 SuperAlpha a day.

Prefer simple alphas on datasets you haven't used. Ten different ideas beat one idea in ten versions.
"""),
    ("7 · Writing good research prompts", """
For **Ask AI** or any assistant:

- Name the dataset, region, universe and delay, and paste the field list. Ask it to use only those field IDs.
- Ask for the **economic reason** behind each alpha in one sentence, and different mechanisms, not variants.
- Set limits: "at most 8 operators and 3 fields", "turnover under 30%".
- Ask for JSON Lines so you can paste the reply into Import: one line per alpha with `tag`, `expr`, `region`,
  `universe`, `delay`, `decay`, `truncation`, `neutralization`.
- After a run, paste results back (Send to Claude makes one compact block) and ask what to test next for the failing gate.
"""),
    ("8 · SuperAlphas", """
A SuperAlpha combines your submitted alphas. You write two parts:

- **Selection**: which alphas go in, e.g. `(self_correlation < 0.4) * (long_count + short_count)`. Valid variables
  include turnover, self_correlation, prod_correlation, operator_count, long_count, short_count, datacategory_count.
  Sharpe and fitness are not available in selections.
- **Combo**: how they're weighted, e.g. `combo_a(alpha, nlength = 250, mode = 'algo1')`.

Press **Preview** first: it's free and tells you how many alphas the selection picks (BRAIN needs at least 10).
SuperAlphas need 100 submitted alphas, and BRAIN asks for 100+ character descriptions of both parts.
"""),
    ("9 · Competitions: Power Pool and SPC", """
- **BRAIN feed** reads your announcements and competitions and finds the month's Power Pool theme. The PowerPool page
  fills it in. Press **Refresh from BRAIN** at the start of each month.
- **Power Pool** rules: Sharpe ≥ 1, ≤ 8 operators, ≤ 3 fields, Power Pool correlation < 0.5, and a description with
  Idea / Rationale for data / Rationale for operators.
- **SPC hub**: write a stock-picking prompt for an LLM, test it, check the JSON (ISIN, MIC, confidence -1..1, horizon
  under 60 days, positive return), track overlap toward ~300 different stocks, then copy the seven fields into BRAIN.
"""),
    ("10 · Phone, cloud server and sharing", """
- **Phone app**: System → Phone app. Choose a PIN, install the free Tailscale app on the laptop and the phone (same
  account), press **Turn on**, open the address on the phone and choose **Install app** (Android) or **Add to Home
  Screen** (iPhone). It works from anywhere, while the laptop is on.
- **Cloud server (24/7)**: System → Cloud server. One command installs the app on a small server (Oracle's free tier
  works), so sims keep running with the laptop off and the phone app works on its own. Move your history there with
  **Download backup** / **Restore**. Keep only one copy's Claude link switched on.
- **Share**: the Share page makes an HTML report, CSV or Markdown of any batch for colleagues. Expressions are hidden
  unless you tick "Include code". JSON Lines exports can be imported by another copy of this app.
- **Give the app to a colleague**: send them the release zip. They sign in with their own BRAIN account and their own
  AI key; nothing of yours is inside.
"""),
    ("11 · Troubleshooting", """
- **Nothing runs**: check Connect. A face check may be due.
- **"Rate limit" or "concurrent limit"**: BRAIN is throttling; the runner waits and retries by itself.
- **The black window flashes and closes**: the app is probably already running. Open http://localhost:8501.
- **Packages failed to install**: check the internet connection and run start.bat again.
- **A page looks wrong after an update**: refresh the browser tab (F5).
- **Log** (System) lists everything the runner did, newest first.
"""),
]
