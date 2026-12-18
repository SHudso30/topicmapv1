# Paste everything below the line into a new Lovable project

Your API is already set to https://topicmap.onrender.com.

---

Build **TopicMap**, a free one-page web app. A visitor enters their website and a main keyword and gets a topic cluster plan for their blog. They can then optionally upload keyword data from Search Console, Ahrefs, Semrush or similar to sharpen the plan.

The app is text-only, with no images or illustrations. It should look clean, calm and professional, like a modern SEO tool: lots of white space, one accent color (blue #1f5eff), a system font, rounded cards and light borders. Support dark mode. Design mobile-first, since most visitors will be on phones.

There is **no login and no database**. All analysis happens in an existing backend API. Store the API base URL in one constant: `const API = "https://topicmap.onrender.com"`.

## Page flow (single page)

### 1. Hero + form
- Headline: "Turn one keyword into a full content plan"
- Subtext: "Enter your website and main keyword. TopicMap reads your pages, gathers real searches, groups them into topic clusters, and shows what to write next."
- Fields:
  - **Your website** (text, placeholder "yourwebsite.com", required)
  - **Main keyword or topic** (text, 2–80 characters, placeholder "e.g. dog training", required)
- A collapsible "More options" section with **Your own keywords** (textarea, optional, placeholder "Paste keywords, one per line")
- Button: "Build my content plan"

### 2. Progress
After submit, `POST {API}/api/analyze` with JSON:
`{ "url": string, "keyword": string, "extra_keywords": string }` (the tool is US-only; no country or language fields)

The response is `{ "job_id": string, "cached": boolean }`. Errors come back as `{ "detail": string }` with status 400 or 429. Show `detail` under the button. A 422 means invalid input: show "Please check the website and keyword."

Poll `GET {API}/api/jobs/{job_id}` every 1.5 seconds. The response is:
`{ "status": "running" | "done" | "error", "steps": string[], "error": string | null, "result": Result | null }`

While running, show a card that says "Analyzing… this usually takes 30–90 seconds" with `steps` as a checklist. Mark the last step as current with a subtle spinner and the earlier steps as done. On "error", show `error`. Stop polling after 6 minutes and show "This is taking too long. Please try again."

### 3. Results (when status = "done")

`Result` shape:
```ts
type Row = {
  order: number | null;          // publish order, null = nothing to do
  hub: string;                   // "Pillar" for the pillar row, otherwise the cluster name
  role: "Pillar page" | "Hub page" | "Article";
  keyword: string;
  status: "Covered" | "Partial" | "Gap";
  action: "Keep & link" | "Optimize existing" | "Create";
  url: string;                   // target URL or suggested slug
  existing_match: string;        // closest existing page ("" if none)
  intent: string; format: string;
  related: string[];             // secondary keywords
  links: string[];               // internal links to add
  cannibalization: string[];     // competing URLs (warn if length > 0)
  data: null | { position?: number; clicks?: number; impressions?: number;
                 traffic?: number; volume?: number; kd?: number; url?: string };
};
type Result = {
  site: string; seed: string; score: number;   // score 0–100
  stats: { pages: number; keywords: number; articles: number; covered: number; partial: number; gaps: number };
  hubs: { name: string; coverage: number; articles: number; page: string | null }[];
  plan: Row[];                                  // plan[0] is always the pillar
  link_to_pillar: { url: string; title: string; relevance: number }[];
  data: null | { sources: string[]; relevant_keywords: number; days: number | null; has_history: boolean };
  quick_wins: { keyword: string; url: string; position: number; demand: number; tip: string }[];
  decay: { type: "page" | "keyword"; url: string; keyword: string; change: string; tip: string }[];
  excluded: { reason: string; count: number; keywords: string[] }[];   // searches left out of the plan
};
```

Render these sections in order. Smooth-scroll to the results when they appear.

**a) Coverage card**
- Big number `score`, "out of 100".
- Stat row: Pages read, Searches found, Articles, Covered, To improve (`partial`), To write (`gaps`).
- One line of explanation: "How much of this topic your site already covers, weighted by how often each subtopic is searched."
- Buttons: "Download CSV" (link to `{API}/api/jobs/{job_id}/plan.csv`), "Download plan (.md)" (link to `{API}/api/jobs/{job_id}/plan.md`), and "Copy plan" (fetch the .md URL as text and copy it to the clipboard; show "Copied").

**b) "Sharpen with your data" card (optional)**
- Title, plus "(optional)" in muted text.
- Text: "Upload a keyword export from the tool you already use. You'll get real search demand, actual rankings, quick wins, and pages losing traffic. Files are read once and never stored."
- A drag-and-drop file zone that also opens a picker on click. It allows up to 5 files, accepts `.csv,.tsv,.txt,.xlsx,.zip` and shows the chosen file names.
- Small chips: Google Search Console, Ahrefs, Semrush, Moz, SE Ranking, Keyword Planner, Any CSV with a keyword column.
- A collapsible "What should I export?" section with:
  - **Search Console:** Performance → last 3 months (or compare with the previous 3 months) → Export → CSV or Excel. Upload the .zip as is.
  - **Ahrefs / Semrush / Moz / SE Ranking:** Organic keywords or Positions report for your domain → Export CSV.
  - **Keyword Planner:** keyword ideas for your topic → Download.
  - **Daily data:** a file with a date column works too. It's split into two periods to spot drops.
- Button "Sharpen my plan" is disabled until files are chosen. On click, `POST {API}/api/jobs/{job_id}/sharpen` as `multipart/form-data`, appending each file under the field name `files`. Don't set the Content-Type header manually. The response is `{ "job_id": newId, "summary": {...} }`. Errors come back as `{ "detail": string }`: show them in red under the button. Then poll the new job id exactly as before and re-render everything with the new result. From then on, use the new job id for downloads.
- When `result.data` is not null, show a soft blue banner in this card: "Sharpened with {sources joined by ', '}: {relevant_keywords} relevant keywords{ days ? ' over ' + days + ' days' : ''}{ has_history ? ', including history' : ''}."

**c) Quick wins** (only if `quick_wins.length > 0`)
- Subtext: "Pages that already rank close to the top. Improving these is usually faster than writing new posts."
- Table with columns Keyword (with the URL path underneath in small monospace), Rank (`#position`, rounded), Demand (`demand` formatted like 1.2k + "/mo"; hide this column on mobile), and Do this (`tip`).

**d) Losing traffic** (only if `decay.length > 0`)
- Table with columns Page or keyword (the keyword in bold with the URL path underneath, or just the URL path), Change (`change`), and Do this (`tip`).

**e) Pillar page**
- A card showing `plan[0]`: keyword, status badge, `action · format`, URL in monospace, "Also target: related", data badges, and "Links out to every cluster below."

**f) Topic clusters**
- Legend: green "Covered" badge, amber "Partial" badge = improve it, red "Gap" badge = write it.
- One collapsible card per hub. The first one starts open. The header shows the hub name, "{articles} articles" plus " + hub page" if `page` is set, "{coverage}% covered" and a thin progress bar.
- Inside, list every row from `plan` where `row.hub === hub.name`:
  - keyword (bold) and status badge
  - `action · format · intent intent`
  - "URL:" plus the url in monospace
  - "Also target: …" if `related` has items
  - data badges if `data` is set: "Rank #x", "12k/mo searches", "320 clicks", "4.1k impressions", "KD 22"
  - "Link to: …" with links separated by " · "
  - if status is Gap and `existing_match` is set: "Closest existing page: …"
  - an amber warning if `cannibalization` has items: "⚠ Several pages compete for this: …"

**g) What to publish first**
- A table of rows with `order`, sorted ascending, top 25. Columns: #, Do (`action`), Keyword, Cluster (hide on mobile).

**h) Existing pages to link to your pillar** (only if `link_to_pillar.length > 0`)
- A bulleted list of URLs in monospace.

**i) Left out of your plan** (only if `excluded.length > 0`)
- Subtext: "These searches came up but aren't from potential US customers, so they don't count toward your score."
- One collapsed card per group: the reason as the title, "{count} searches" on the right, and the keywords inside separated by " · ".

Footer: "US search data only. Keyword ideas come from public search suggestions. The score estimates content coverage. It is not a Google metric."

## Rules
- Render all API text as plain text, never as HTML.
- Only make links clickable if they start with https://.
- Make long URLs wrap with `break-all`.
- Badge colors: Covered = green, Partial = amber, Gap = red. Use soft tinted backgrounds that work in dark mode.
- Format numbers with k for thousands (1,200 → 1.2k; 33,100 → 33k).
- Add SEO meta tags: title "TopicMap: Free topic cluster & content plan generator"; description "Enter your website and a keyword. Get a topic cluster map, topical coverage score and a prioritized blog plan."
