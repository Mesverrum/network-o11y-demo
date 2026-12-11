# Build: Halvorsen Motors SOC investigation console

Draft only. Do not publish, share or make this page public. It runs on this stack (networko11ydev) for an internal demo.

**Audience safety.** Halvorsen Motors is a made-up automaker and every record is synthetic. Do not name any real car company, real customer or real person anywhere on the page, in copy, examples or placeholders. If you need an example name, use one from the data files.

## 1. What this is

A single-page investigation console for a security detection team at a large automaker. The eight dashboards in folder "Halvorsen Motors SOC (demo)" (`hm-*`) are the **source of the queries and the words**. They are not the design. Do not rebuild them as a page of panels.

The reason this is a Grafana Page and not another dashboard is the picture. Dashboards can only show a grid of stats, tables and charts. This page has to feel like a place an analyst walks through an intrusion: a room that reacts, a map that grows, a story that lights up. If a screenshot of the page could be a Grafana dashboard, it is wrong. Rebuild it.

**The unforgettable thing:** the hop map. The attacker moving from a workstation, through a jump host, onto the plant floor, drawn as it is discovered, with the factory visually separate from the office. Everything else supports that moment.

"Paint by numbers" is the interaction, not the look. An analyst who has never seen this environment always knows what to look at, what bad looks like, and what to click next. The guidance is bold and spatial. It is not a column of markdown next to a table.

### Visual bar (read this before layout)

Commit to one look and execute it: **cinematic dark operations floor**. Near-black field, one warm accent (Grafana orange `#FF671D` used rarely, for the thing you want clicked), verdict red / amber / green only when a number or a node is actually bad or clear. Type does the hierarchy: a verdict or a lead count is enormous; supporting text is small and quiet. Motion is part of the product, not polish added at the end.

`evidence[].kind` (`stat`, `table`, `timeseries`, `logs`) is the **shape of the data**, not a widget to drop on a grid. Same numbers, different picture:

| Data shape | Do not render as | Render as |
|---|---|---|
| `stat` | a Grafana stat tile | a number big enough to read from across a room, with the threshold color bleeding into the surface behind it |
| `table` | a Grafana table with a legend | a ranked list or a set of clickable entities. The linked column is the thing you press. Other columns are context on that entity, not a spreadsheet |
| `timeseries` | a panel with a right-side legend table | a spark or a strip that shows the shape (a flat beacon, a burst of uploads). Label the series on the mark, not in a table |
| `logs` | a log panel with wrapped JSON | a vertical story, time on the left, one sentence per event. Oldest first. No label dump |

Forbidden, even if it would be faster:

- Grafana panel chrome: title bar, description tooltip, legend table, "No data" panel frame
- A 24-column grid of equal cards
- Six identical lead cards in a row
- A workflow step that is "text card on the left, table on the right" with no other idea
- Inter-on-dark with a thin border and a red number, which is the default and reads as a dashboard skin
- Decoration that does not answer the step (no fake radar sweeps, no matrix rain, no car photography)

Before writing components, write down, in a comment at the top of the page source: "The unforgettable thing is the hop map, and this page is not a dashboard because ___." Fill the blank with the spatial choice you actually made.

## 2. Data you will receive

Seven JSON files follow this prompt, one per message. Together they are one object; merge them by concatenating every `workflows` array in order and keeping `meta` and `link_params` from the first file. Embed the merged object as `const KIT` verbatim. Do not retype queries or card text.

| File | Holds |
|---|---|
| `02a-meta-triage-case.json` | `meta` (datasource, replay note, query notes), `link_params`, the `triage` workflow (six leads) and `case` (timeline) |
| `02b-wf1.json` to `02g-wf6.json` | one workflow each: WF1 sign-in, WF2 endpoint, WF3 lateral movement, WF4 exfiltration, WF5 plant floor, WF6 vehicle API |

Shape of a workflow: `id`, `title`, `description`, `variables[]` (name, label, default, optional `choices`), `intro[]` markdown, `leads[]` (triage only), `steps[]`, `decide`.

- A step has `n`, `title`, `card` (`look`, `bad`, `if_bad`, `if_clean`, optional `links`) and `evidence[]`.
- An evidence item has `kind` (`stat`, `table`, `timeseries`, `logs`), `title`, `expr` (LogQL, a string or an array for several series), `query` (`instant` or `range`), and optionally `help`, `unit`, `thresholds`, `legend`, `value_column`, `links`.
- A table link is `{column, label, workflow, params}`. Each param value says where it comes from: `cell` is the clicked value, `row.<col>` is another column in that row, `var.<name>` is the current workflow variable, `literal:<x>` is fixed.
- Markdown may contain `[[Label]]`. That is a link: find the entry with the same `label` in the sibling `links` array and render a button that opens that workflow with those params.
- `decide` has `markdown`, optional `links`, and `rule`: `verdict`, `when` (boolean over step verdicts, `s1` means step 1 was marked Suspicious), optional `also`, `next_if_true`, `close_if_false`.

## 3. Queries

All data comes from the Loki datasource `{"type":"loki","uid":"grafanacloud-logs"}` on this stack. No other external call and no runtime CDN.

- Before running an `expr`, substitute `$__range` with the selected range as a duration in seconds (`10800s`), `$__interval` with the step you chose for that chart, and every `$name` or `${name}` with the current workflow variable. Regex special characters in user values are fine as is; the values are plain hostnames and user names.
- `instant` queries return one row per label set. A `table` shows every label as a column plus the value under `value_column`, sorted by value descending. A `stat` shows the single value, colored by `thresholds` (the highest `from` the value reaches wins; null `from` is the base color). No result means 0 for a stat and "Nothing found in this range" for a table.
- `range` queries drive `timeseries` (bars when `style` is `bars`) and `logs` (oldest first, show the time and the formatted line, nothing else).
- Run the queries for the visible step only, and cache results per step and variable set until the range changes.

## 4. Layout

Full viewport, no page scroll on the main views (the report may scroll). The eye lands on one thing. Chrome stays out of that thing's way.

Type: a real display face for the giant numbers and verdicts (something with presence, not Inter), a readable text face for the cards, a monospace only for hostnames, users, IPs and queries. Do not set the whole UI in one face.

- **Top bar, thin:** wordmark "HALVORSEN / SOC", the time range (last 1h, 3h, 6h, plus **Latest attack cycle**), the case name, a small "synthetic" mark. View switch is not a row of Grafana tabs. Use five words that feel like places: Floor, Step, Map, Story, Report.
- **Case rail, always visible, narrow.** Entities as a vertical stack grouped by kind, the trail as a drawn line rather than "WF2 > WF3", verdict dots, open actions. A chip opens the workflow that fits that kind. The rail is the memory of the case. It should look collected, not like a variable list.
- **Stage:** the current place, edge to edge. Transitions between places are short and directional (the next step comes in from the right, a hop draws itself onto the map). One orchestrated move per change. No scattered fades on every chip.

**Latest attack cycle:** the scripted intrusion starts at the top of every UTC hour and runs about 30 minutes. If the current UTC minute is 32 or later, use this hour; otherwise use the previous hour. Range is that hour's start to start plus 35 minutes. Show a one-line note explaining the replay (from `meta.replay`).

## 5. Views

**Triage (Floor).** Not six equal cards. The leads stay in order A to F, but the hot ones (red threshold) take the stage and the quiet ones shrink to a row you can still open. Each hot lead is a scene: the giant count, one sentence of `why`, and the top entities from its table as things you can grab. Green leads recede to a name and a zero. Clicking an entity starts a new case named after it (or adds to the open case; ask with two buttons), records the lead, and opens the linked workflow.

**Workflow (Step).** One step owns the stage. The analyst should feel they are being walked, not shown a report.

- A thin progress rail of dots, one per step plus Decide, colored once a verdict is saved. Variables are small editable chips, not a template-variable bar.
- The step number and title are the headline. The four card lines (Look at, Suspicious if, If suspicious, If clean) read as a short briefing under it, not a boxed markdown panel.
- Evidence is composed for that question. A single number is the whole answer when the question is a count. A list of hosts is a list you click, with the count as weight, not a table. Two series that should be compared sit in one picture. Never dump every evidence item into the same widget just because `kind` repeats.
- Under the evidence: three buttons, **Suspicious**, **Clean**, **Can't tell**, plus a one-line note field. Pre-select a suggestion, never a final answer: suggest Suspicious when any stat is at its red step or a `logs`/`table` on that step returns rows that the card calls bad; otherwise leave unselected. The analyst confirms with one click. Saving a verdict advances to the next step.
- Table cells with a link render as buttons. Clicking one adds the value to the case as an entity, records the breadcrumb ("from WF2 step 3"), and opens the target workflow with the params resolved.
- **Ask Assistant** (small, secondary) on each step: send the step title, card text and a compact summary of the evidence rows, and show the reply under the evidence as "Assistant's read, check it". If inline Assistant is not available, hide the button.
- **Decide** step: evaluate `rule.when` against the saved verdicts (`can't tell` counts as not suspicious, and say so). Show the verdict sentence large, the steps that drove it, the `markdown` with its `[[links]]` as buttons, and the "Do these now" items as a checklist saved to the case. If the rule is false, show `close_if_false` and a **Close lead** button. Show `rule.also.say` when its condition holds.
- WF5 keeps its safety text at the top of every step, not just once.

**Hop map (Map).** This is the poster view. Full stage, dark field, two territories the eye can separate without a legend: the office and IT side, and the plant (hosts named `JMP-`, `EWS-`, `HMI-`, `PLC-`, plus anything reached through an `ot-*` zone) drawn as a distinct floor, warmer and walled off. Nodes are machines with a name you can read. Edges draw themselves when discovered and carry the account and the port or logon type. Node color is the worst verdict saved for that host on WF3 steps 1 to 3. Clicking a node makes it the current hop and opens WF3 step 1. Auto-traced nodes (see below) are visibly unfinished until the analyst opens them: dashed, dimmer, labelled "not reviewed". A containment strip along the bottom lists every node, its accounts, and a checkbox. Do not render this as a node graph inside a panel frame, and do not use a default force-layout that dumps every node in a hairball. Place office hops on one side and plant hops on the other so the crossing is the picture.

Every time the analyst follows a destination from WF3 step 4, add the node and the edge. **Auto-trace** runs the two step 4 queries recursively from the current host, breadth first, up to six hops and forty nodes, and draws those in the unfinished style.

**Timeline (Story).** Not a log panel and not six swimlanes of raw lines. One horizontal story for the whole case. Query `{service_name=~"secdemo-.+"} |~ "(?i)(<entities joined by |>)"`, escaped. Lay events on a time axis, grouped into a few bands by source (identity, endpoint, network, plant, vehicle) so the eye reads a band, not a service name. A tactic spine above it lists ATT&CK in order (Initial Access through Impact, plus ICS Impair Process Control) and lights a tactic when an event carries it. Scrubbing or clicking an event shows one sentence, the entity, and the technique. The earliest event is marked "first evidence" and is the thing the eye hits. Pull `technique_id` and `tactic` from the JSON line when present.

**Report.** This one can look like a document. It is the leave-behind, not the demo. Generated markdown: case name, time range, entities by kind, the trail, each workflow's verdicts and notes, the Decide outcomes, open and done actions, earliest and latest events. A **Copy** button. Optionally **Draft summary with Assistant** writes three sentences above it, labelled as a draft. Even here, lead with the picture of the path (a small static echo of the hop map) before the prose.

## 6. State

Persist cases in per-user storage: a list of cases, each with id, name, created time, range, entities, trail, verdicts keyed by workflow, variable set and step, notes, checklist state and hop map. Reload restores the last open case and view. Provide **New case** and **Delete case**. If storage is not available, keep state in memory and say so in the rail.

## 7. Empty and failed states

- No data for a step: "Nothing found in this range." with a **Latest attack cycle** button. Never invent rows.
- Query error: show the error text small under the panel and keep the rest of the step usable.
- Counters show 0, not blank.

## 8. Done when

1. Triage loads live counters for all six leads.
2. Clicking `carlos.ortega` (or whoever Lead A shows) in Lead A opens WF1 with `user` set, and the case rail shows the user.
3. A full path works without typing: Lead B host to WF2, WF2 step 6 to WF3, WF3 step 4 hop to the jump host, then the engineering workstation, then the HMI, each hop drawn on the map; WF3 step 5 asset to WF5.
4. Decide on WF1 shows "Account compromised" when steps 1 and 2 are Suspicious.
5. Report copies a markdown case with every entity and verdict from that path.
6. No real company or person names anywhere.
7. A screenshot of Floor, Step, Map or Story could not be mistaken for a Grafana dashboard. The hop map reads as office versus plant at a glance. Giant type carries the hot number. There is no panel chrome.

Build it. Draft only. Do not publish or share. The visual bar in section 1 outranks speed. A plain but complete page is a failed build.
