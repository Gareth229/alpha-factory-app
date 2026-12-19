"""Side notes shown on every screen."""

HELP = {
    "Start": """
**What this app does**

You (or Claude) write alpha ideas, the app sends them to BRAIN through the official API,
waits, and collects every number. No copy-pasting.

**One click**: *Ask Claude for new alphas* on Home sends a brief; Claude picks a less crowded dataset, writes a batch and the app simulates it. The **Research board** shows every batch's progress and best result.

**The loop**
1. **Connect**: sign in once (password stays in Windows Credential Manager).
2. Fill the queue: **Factory** (dataset ➜ hypotheses) or **Import from Claude** (paste Claude's reply).
3. **Run**: press Start. You can close the browser tab; the runner keeps going while the black window is open.
4. **Results**: green = passes every gate. Red = what failed.
5. **Send to Claude**: copy one block, paste it into the chat, get the next batch.
6. **Submit** stays manual. Always.

""",
    "Connect": """
**Sign in**

- Use your BRAIN email and password. Tick *Remember* to store them in Windows Credential Manager (not in a file).
- **Biometrics on?** After *Sign in* you get an **Open face check** button. Do the check in the browser tab that opens, come back, click **I finished the face check**.
- A session lasts up to 4 hours. When it expires mid-run, the runner pauses and this page shows the face-check button again; finish it and press Start. Nothing is lost.
- Don't hammer *Sign in* after a wrong password: repeated failures can lock the account.

**Refresh platform lists** pulls the allowed regions/universes/neutralizations and your operator list from BRAIN, so dropdowns and pre-checks match *your* account.
""",
    "Factory": """
**Dataset ➜ hypotheses**

1. **Settings**: region preset fills sensible defaults (the grey note says the region's traps).
2. **Fields**: type a dataset ID (e.g. `analyst4`) and *Load*, or paste a field list.
3. **Roles** (this is where the economic sense lives). For each field say what it *means*:
   - `signal+` higher = better, `signal-` higher = worse, `signal?` unsure (gets **SIGN?**)
   - `scale` denominator, `pair` comparison leg, `gate` event/attention, `risk` uncertainty
   - Fastest: ask Claude *"assign roles for these fields"* and paste its `field: role` lines into **Paste roles**.
4. **Mechanisms**: each template is one economic story. Start with 2-3 and one lookback.
5. **Preview**: every candidate is pre-checked (fields, operators, caps, vector/matrix) before it costs a sim. Untick what you don't want, then **Add to queue**.

WorldQuant's own advice: one lookback, one neutralization, 10-50 sims, then widen only what works.
""",
    "Import from Claude": """
**Paste Claude's reply as-is.**

The app finds every code block, the *Alpha N* heading above it, the one-line rationale, and SIGN? / common factor flags.

Also accepted:
- JSON Lines, one alpha per line:
  `{"tag":"A1","expr":"...","region":"GLB","universe":"TOP3000","decay":4,"neutralization":"INDUSTRY","mechanism":"change","rationale":"..."}`
- Plain expressions separated by blank lines.

Settings missing from the paste come from the panel on this page. Duplicates (same expression + settings) are skipped automatically.
""",
    "Run": """
**Runner**

- **Start** sends queued alphas in multi-simulations (up to 10 per request, same region/delay).
- **Stop** sends nothing new; sims already running are saved and finish on the next Start.
- **Reserve**: the runner stops when BRAIN says fewer than this many sims are left today (read from `X-Ratelimit-Remaining`).
- Crash or closed window? Start again: running sims are re-polled, not re-simulated.
- A multi-sim fails as a whole if one alpha is invalid. Set *Alphas per request* to 1 and requeue to isolate it.

Errors show BRAIN's own message (e.g. *unknown variable*).
""",
    "Results": """
**Reading results**

- **Verdict**: PASS = platform checks + region rules pass. PASS* = self-correlation still pending (run *Full check*). FAIL lists the failing gates.
- **2Y~** is an approximate last-2-year Sharpe from the PnL. Single-dataset alphas need about 2.38 at D1.
- **Full check** calls BRAIN's submission check (self and prod correlation). It can take several minutes.
- **Flip twin** queues the negated alpha. In TWN/KOR/CHN −alpha is not the opposite alpha, so the twin is a real test.
- **Mark candidate** sends it to the Submit page.

**Organising**
- **Search** matches tags, alpha IDs, expressions, notes and labels. **Labels** are your own folders.
- Pick **one row** for details: labels, notes, and **Ask Claude to improve this** (Claude sends back a small batch that tests the failing gate).
- Tick **several rows** to label them together, mark candidates, or **compare**: a PnL correlation table (local, ~4 years) and the Sharpe of an equal-weight mix. Pairs at 0.7+ would fail self-correlation together.
""",
    "SuperAlpha": """
**SuperAlpha = your submitted alphas, combined.**

- **Selection** decides which alphas go in (up to the *selection limit*). **Combo** decides their weights.
- **Preview selection** is free: BRAIN says how many alphas the code picks. Use it to check variable names before spending a sim.
- Combo starters use `combo_a(alpha, nlength, mode)`, taken from your account's operator list. Try algo1/2/3 once each.
- Gates are the same as alphas except turnover: 2% to 40%. One SuperAlpha submission per day.
- BRAIN opens SuperAlphas after **100 submitted alphas**. Before that the sim is refused and costs nothing.
- **Ask Claude to design some** sends a brief; Claude replies with a SuperAlpha batch that the app runs by itself.
- *Operators & tips* lists every SELECTION and COMBO operator your account has, with exact syntax (refresh on Connect).
""",
    "Send to Claude": """
**Close the loop**

Pick a batch, click the copy icon on the block, paste it into Claude. One line per alpha with settings, Sharpe, Fitness, turnover, returns, drawdown, margin, 2Y, failing gates and the expression. That is everything Claude needs to log results and write the next batch.
""",
    "Submit": """
**Manual only.**

1. Mark candidates on Results.
2. Run **Full check** here (correlations).
3. Type the alpha ID to confirm, then Submit.

The counter shows today's submissions (limit 4 per day). Nothing is ever submitted automatically.
""",
    "Pool": """
**Your submitted pool**

The diversity view shows how many alphas you have in each region × delay × data category (pyramid cell). Favour empty cells: they add the most to your pool and pyramid count.

The second table shows what this app has simulated, by mechanism, so you can see which ideas you keep repeating.
""",
    "Claude link": """
**Claude does the thinking, this app does the work.**

- Claude writes batches into the private GitHub repo; the app imports, pre-checks and simulates them.
- Results flow back by themselves. You just chat with Claude.
- **Max sims/day** caps what Claude's batches can spend.
- **Update** pulls the newest version from the same repo and restarts the app.
- **💡 Ask for an improvement** (left) sends your idea to Claude.
""",
    "My BRAIN": """
**Your submitted work, pulled from BRAIN.**

- **Pull my BRAIN library** reads every submitted alpha and SuperAlpha. No simulations are used.
- **Include PnL** adds one request per alpha (cached after the first pull). It gives the 2-year Sharpe, the Sharpe *after* the submission date (how the alpha behaved out of sample), and a crowding check: which of your alphas move together.
- The summary goes to Claude through the GitHub link, so new ideas avoid what you already have and learn from what held up.
- Your best SuperAlphas appear as starting points on the SuperAlpha page.
""",
    "Ask AI": """
**Research with an AI model without leaving the app.**

- Pick the provider and model in **AI settings** first. Your key stays in this computer's keychain.
- **Attach my latest results** / **Attach my pool summary** add that data to your question. Leave them off on free tiers if your alphas are private.
- Ask for alphas "as JSONL" and a **Review in Import** button appears under the reply: the alphas go through the usual pre-check before anything is queued.
- The bar at the bottom of every page sends a question here.
- The AI can't simulate. Treat every idea as untested until BRAIN says otherwise. Nothing is ever submitted for you.
""",
    "AI settings": """
**One form for every provider.**

1. Choose a **Provider**. The base URL fills itself in.
2. Paste your **API key** (use **Get a key** if you don't have one) and press **Save**.
3. Press **Load models** to fetch the provider's current list, pick one, then **Test**.

Free tiers are fine for learning the app. For private alpha work, a paid key is safer: free tiers may log prompts.
A claude.ai Pro plan has no API access; the Claude API is billed separately at console.anthropic.com.
""",
    "Template sweep": """
**Test one idea across a whole dataset.**

1. Paste an alpha and write **x** where a field should go. Use **y** and **z** for a second and third field, or names in braces like `{signal}`.
2. Choose the settings (region, universe, neutralization...).
3. For each blank, type a **dataset ID**. Different blanks can use different datasets: that's how you mix signals. Filters narrow the fields (type, coverage, words to include or skip).
4. Review the list, untick anything you don't want, then **Queue** or **Queue and run**.

Tips: start with one blank and a small cap (50) to see which fields carry signal, then add a second blank with the best ones. Each alpha costs one simulation; ones you've already simulated are skipped automatically.
""",
    "PowerPool": """
**Many simple, different ideas on one dataset, in one click.**

1. Type the month's **Power Pool theme** (optional) and choose the settings.
2. Enter a **dataset ID**. Filters drop low-coverage or unwanted fields.
3. Choose **how many** (start with 50, up to 500) and who writes them: built-in ideas (free), AI, or both.
4. **Generate**, review, then **Queue** or **Queue and run**.

Every alpha keeps to Power Pool limits (8 operators, 3 fields) and gets the 100+ character description. After the sims, open the best ones in Results and check Power Pool correlation (< 0.5) before you submit, by hand.
""",
    "SPC": """
**Write, test and track Systematic Prediction Challenge prompts.**

1. Use the **guided builder** (five questions) or paste your own prompt, then clear the **checklist**.
2. Fill the seven fields BRAIN asks for: name, text (10,000 characters max), model, version, frequency, weight.
3. **Test with AI** or paste the output from your model into **Sample Output**. The checker flags bad JSON,
   wrong ISIN check digits, bad MIC codes, confidence outside -1..1, horizons of 60+ days and non-positive returns.
4. **Save**, copy the fields into BRAIN's SPC form, then **Mark submitted** under My prompts.
5. Watch **overlap**: BRAIN wants about 300 different stocks across your prompts.

Submission is always done by you on BRAIN.
""",
    "BRAIN feed": """
**Your BRAIN announcements, competitions, theme datasets and pyramid multipliers.**

Press **Refresh from BRAIN** (sign in first). The app reads them with your session; nothing is changed.
It detects this month's **Power Pool theme** from the announcements and fills it in on the PowerPool page.
If a Claude link is set up, a copy goes to the repo so Claude can plan research around the theme.
""",
    "Insights": """
**What's working, and what's safe to submit.**

- **Simulations / pass rate** for the period you pick, per day, per idea, per dataset and per region. Feed what passes, stop what doesn't.
- **Correlation screen**: every unsubmitted passer with its self/prod correlation status. Press the button to run BRAIN's check on the best unchecked ones (a few minutes each).
- On **Results**, open any passing alpha for its **Robustness pack**: about 6 sims (decay, truncation, neutralization, universe, lookbacks) that show whether the edge is real or tuned.
""",
    "Appearance": """
**Make it yours.** Ten dark colour themes, plus a custom accent colour. Your choice is saved on this computer and applies everywhere at once.
""",
    "Log": "Everything the runner did, newest first. Useful when something looks stuck.",
}
