# MetroNet workshop — alerts, grouping, inhibition, IRM, investigations

Loose facilitator script for the afternoon on [baef86](https://baef86.grafana.net/). Read the numbers off the screen. They move. The shapes below do not.

Attendees can walk the same story as a learning path: [Alerts to IRM — Metronet Edition](https://baef86.grafana.net/?doc=api:metronet-afternoon-ops-lj). It sits next to Anas’s morning makeover path. Click steps offer **Show me** and **Do it**, the same pair as his. Show me points at the control. Do it clicks it. Steps that only ask them to read a panel stay Show me. Those clicks sit in titled sections, one task each, and a finished section collapses. The goal, the takeaway, and the quiz stay outside the section.

This afternoon stays on Megan's Evansville telemetry (`prometheus-evvlab`, `loki-evvlab`), plus the ecommerce IRM template that already ships on the stack. The lab rules notify the Commerce GMA integration on that template, so alert groups and escalations are real on screen. The people on those schedules are fictional `example.com` users with no phone, Slack, or Telegram attached, so nothing leaves the stack.

Come back to this when the room gets lost. A firing alert instance means the condition is true. Grouping decides how many notifications that becomes. Inhibition decides which of those notifications to suppress, because a parent alert already explains them. IRM is who would be notified. Investigations is how you ask why.

| Stop | Open this first |
| --- | --- |
| Alert board | https://baef86.grafana.net/d/evv-alert-inhibition |
| Access enrichment | https://baef86.grafana.net/d/evv-access-enrichment |
| Alert rules | https://baef86.grafana.net/alerting/list?search=namespace:%22EVV%20Lab%20Network%22 |
| How they notify | https://baef86.grafana.net/alerting/routes |
| On-call schedules | https://baef86.grafana.net/a/grafana-irm-app/schedules |
| Escalation chains | https://baef86.grafana.net/a/grafana-irm-app/escalations |
| IRM alert groups | https://baef86.grafana.net/a/grafana-irm-app/alert-groups |
| Device details | https://baef86.grafana.net/d/ktranslate-device-details |

Suggested pace if you do all five: about 30 minutes. Alerts, grouping, and inhibition are one pass on the EVV folder. IRM is a jump to the ecommerce rotation. Investigations is one rule, one prompt.

---

## Folders (RBAC)

Master copies live in **Network Observability** (the ktranslate boards) and **EVV Lab Network** (the alert and enrichment boards). Only Anas and Marc can edit those. Everyone else can open them.

Each person who has a login gets a folder named `Network Observability — <name>`. That person and Anas are the editors. When the room builds on **04. Network Device Details**, they **Save as** into their own folder. Grafana must assign a new UID. Cancel if the dialog offers to overwrite `ktranslate-device-details`.

**Click:** Dashboards → **Network Observability** → **Manage permissions**. The Editor role is not on the list. Then open one person's folder and show that only they and Anas are editors.

---

## Before you start

- Time range on the alert board: **Last 1 hour**. It refreshes every 30 seconds.
- Confirm the stat row is not empty. You want Link down, Lower-layer down, BGP state change, and Far-end reject above zero. SNMP peer not established should be zero. Device unreachable may be one (`KNTPINLBR06`, SNMP poll timeout).
- Both EVV routes go to **Commerce GMA**. Open [IRM alert groups](https://baef86.grafana.net/a/grafana-irm-app/alert-groups), confirm **Mine** is off, and confirm at least one firing group with a network rule title (**Link down** is the one you want) has Integration **Commerce GMA**. If there is none, see the Link down row in the troubleshooting table before the room fills. Do not move the routes to Platform, Frontend, or Telescope, and do not put attendees on the commerce rotation.
- Skip the **Training** schedule. It has a coverage gap. Use Commerce, Platform, or Frontend.

---

## 1. Alerts

**Say:** We are not going to scroll 1,200 ecommerce alerts. This folder is six network rules against the lab they connected. A firing alert instance means the condition is true, and it does not mean anyone has been notified.

**Click:**

1. Open the [alert board](https://baef86.grafana.net/d/evv-alert-inhibition). Read the **Firing** row out loud. Do not memorize the counts.
2. Open [Alert rules](https://baef86.grafana.net/alerting/list?search=namespace:%22EVV%20Lab%20Network%22). The filter is `namespace:"EVV Lab Network"`. That is **one folder**. The two indented rows are rule groups, not a second folder: **EVV Lab / network** (the six live rules, every 1 minute) and **EVV Lab / enrichment** (the mock subscriber spreadsheet from the end of the path, every 30 seconds). Tell them that second group is later. The page is a tree (Grafana-managed → folder → groups). The path's Do it clicks the name **EVV Lab / network**, which opens the group page. The arrow on the left opens the rules in place. Either is fine.
3. Point at **Link down** and its instance count. Say: a physical port is down, so traffic cannot pass that cable. Each instance is one port. `if_interface_name` is the port name. `device_name` is the router. Oper-status **2** is just the code Grafana stores for "down."
4. Point at **Lower-layer interface down**. Say: this is not a second broken cable. A VLAN or subinterface sits on a physical port, and when that port is already down the interface on top of it goes down too. Oper-status **7** means "down because the port under me is down." A few rows are LAGs, a bundle of ports acting as one link. Those do not have a single down parent. We separate them in the inhibition step.
5. Point at **BGP peer state change**, then **Far-end peer rejected session**. Say: a BGP peer is the neighboring router this box exchanges routes with. Both alerts are syslog on `KNTPINLBR06` for `10.192.92.20` and `10.192.92.21`. The first says that neighbor session is in a bad state. The second is the other router rejecting the same session. Two alerts, one incident, on purpose, so we can suppress the second notification later.
6. Point at **Far-end BGP peer not established** and say it is quiet on purpose. This rule does not read the log. It asks SNMP whether the neighbor session is up right now, and the SNMP poll still says up, including those two neighbors on `KNTPINLBR30`. The log saw the problem first. If this rule starts firing for the same neighbor, the state-change alert suppresses its notification too.
7. Point at **SNMP device unreachable** if it is firing. Say: the collector asked `KNTPINLBR06` for its stats and got no answer. That is the router itself not responding, not a customer modem, and not the same problem as the neighbor session.
8. Open [Far-end peer rejected session, Instances](https://baef86.grafana.net/alerting/grafana/evv-far-end-peer-down/view?tab=instances). The rows in the table say **Alerting**. Point at **Inhibited** next to the rule name, after the Provisioned tag. That word is the only marker, and it is easy to miss. The notification for these instances is held. The rows do not change. Save the parent-and-child explanation for the inhibition step.

**Handoff if someone asks to see the port:** Device Details, variable `instance` set to the `device_name` on the alert. Example: [KNTPINLBR30](https://baef86.grafana.net/d/ktranslate-device-details?var-instance=KNTPINLBR30&var-datasource=afzqa2cuhdwqod). Datasource is already prometheus-evvlab.

**Do not claim:** a pulled optic notifies every PON customer. That customer layer is not in this dataset. The alerts you can show are the port, the logical interface under it, the BGP syslog, and a router whose SNMP poll timed out.

---

## 2. Grouping

**Say:** Forty firing link-down instances are not forty notifications. Grouping collapses them before anyone is notified. Match on the alert name and the device, wait a few seconds so the burst lands in one group, and send one notification per device.

**Click:**

1. Open [Notification policies](https://baef86.grafana.net/alerting/routes).
2. The first route is `demo = evvlab-network`. Receiver is **Commerce GMA**. Group by `alertname` and `device_name`. Group wait is 30 seconds. It does not continue, so these alerts do not also fall through to the Platform, Frontend, or Telescope routes under it.
3. Stay on that route. Say: that group key is the alert group. Grafana waits 30 seconds, gathers every firing Link down instance with the same alert name and the same device, and sends one notification for the batch. Twelve down ports on one router are still twelve firing instances, and one alert group. A second router is a second group. The port name is not part of the key, so it does not split the notification.
4. Open [IRM alert groups](https://baef86.grafana.net/a/grafana-irm-app/alert-groups). The **Mine** switch above the table is off by default; say what it does. Mine only lists groups assigned to the logged-in user, and the commerce rotation is fictional, so Mine is empty for the room. Do not add the attendees to that rotation. A real user on Commerce Primary can get a real notification. The lab groups have Integration **Commerce GMA**. IRM titles a pile after its newest alert, and the Commerce GMA grouping template is not per rule, so the title may read **Link down**, **Far-end BGP peer not established**, or another rule name, and it can change during the hour. Checkout and chat latency are the ecommerce template. Open the top Commerce GMA group with a network title and expand **Grouped alerts** at the bottom of the left column. IRM folds one step further than Grafana did: each grouped alert is one router's notification with that router's ports in the payload. Grafana decided the batch. IRM decided the pile.

Grouping cut the duplicate notifications. It did not decide that a child alert is noise. That is the next segment.

---

## 3. Inhibition

**Say:** You will not find a button for this. Grafana 13 can run an inhibition rule, and it does not give you a screen to create or edit one. The rules on this stack were loaded through the API. The child instance stays firing. You just do not notify for it. The only marker in the product is the state next to the child rule's name. It reads Inhibited. The rows under Instances do not change.

An inhibition rule is three questions. Which firing alert is the parent. Which alert is the child. Which labels have to match, so a down port on one router does not swallow a down port on another.

**Click:**

1. Open [Far-end peer rejected session](https://baef86.grafana.net/alerting/grafana/evv-far-end-peer-down/view). Point at the state next to the rule name. It reads **Inhibited**. Say there is no New inhibition rule page, and there is no badge on the instance row. Docs, if someone asks for the product page: [Configure inhibition rules](https://grafana.com/docs/grafana-cloud/alerting-and-irm/alerting/configure-notifications/inhibition-rules/).
2. Back on the [alert board](https://baef86.grafana.net/d/evv-alert-inhibition), row **Inhibition impact**.
3. **Lower-layer held** is the first rule. Parent is Link down, child is Lower-layer interface down, and they have to be the same router and the same physical port. Open the table and read one row: device, child interface, parent port. The child is a VLAN or a subinterface sitting on a cable that is already down.
4. **Lower-layer still notifying** is the rows that failed that match. Open that table. Those are LAGs, a bundle of ports acting as one link, and named logical interfaces. Nothing under them is a down physical port, so they still notify. The rule does not mean be quiet about this router.
5. **Far-end reject held** is the second rule. Parent is BGP peer state change, child is the far-end peer alerts, and they have to share the peer address. Held is the peers that also have a state-change alert. **Far-end reject still notifying** is the ones that do not. Read the numbers on the screen. The syslog and the SNMP poll can be on different routers. The peer address is what has to match.
6. Show **Unreachable devices**. `KNTPINLBR06` stays. That alert is about the router the SNMP poll is talking to, and neither rule names it. A syslog line about a neighbor should not hide the box that stopped answering SNMP.
7. On that same rule, open **Instances**. Every row says **Alerting**. That is the evaluation state. The condition is still true, so the row does not change. Open [BGP peer state change](https://baef86.grafana.net/alerting/grafana/evv-bgp-state-change/view) and the state next to that name still says **Firing**. It is the parent.

Cheat sheet, for you. Do not read the role names to the room.

| Parent, still notifies | Child, notification held | Labels that must match | Rule name |
| --- | --- | --- | --- |
| Link down | Lower-layer interface down | `device_name` and `parent_port` | `evv-link-inhibits-lower-layer` |
| BGP peer state change | Far-end peer alerts | `peer` | `evv-bgp-log-inhibits-far-node` |

`parent_port` is the physical name. A child like `xe-0/1/10:2.16386` or `1/1/c13/1` is held only when that parent port is the thing that is down.

**PON line, if it comes up:** Haley pulling an uplink optic would light **Link down** on that port and hold the logical interfaces under it. It would not suppress a list of PON customers. Those customers are not in this dataset.

---

## 4. IRM

**Say:** The network rules notify the ecommerce rotation that already lives on this stack. It is a real escalation chain: a schedule, a wait, a wider ring, another wait, then leadership. The names are fictional, so this is the safe place to watch a link-down walk the whole thing.

**Click:**

1. Open [Escalation chains](https://baef86.grafana.net/a/grafana-irm-app/escalations). Open **Commerce Critical**. Walk the steps:
   1. Notify whoever is on **Commerce Primary**.
   2. Wait 5 minutes.
   3. Notify the commerce team.
   4. Wait 10 minutes.
   5. Notify **Senior Leadership On-Call**.
2. Open [Schedules](https://baef86.grafana.net/a/grafana-irm-app/schedules). Open **Commerce Primary**. Point at who is on call now, then at the three shifts: EMEA business hours, AMER business hours, and a 24×7 fallback. Names are fictional users on a weekly rotation. Do not memorize who is on call. The calendar will have moved.
3. If you want a second beat, **Platform Critical** and **Frontend Critical** are the same shape. **Commerce Off-hours Critical** starts on **Support Follow-the-Sun** (EMEA hours, AMER hours, overnight, fallback) and then goes to leadership after 10 minutes.
4. Optional: **Demo Schedule** is a pair rotation, one week on and two weeks off. Useful if someone asks “can two people share a shift?”
5. Close the loop on an alert group. Open [IRM alert groups](https://baef86.grafana.net/a/grafana-irm-app/alert-groups) with **Mine** off, open the top Commerce GMA group with a network title, and read the **Escalation timeline** down the right side. Commerce GMA picks the chain from severity and the London clock at the moment the first instance started: critical on a weekday 08:00 to midnight London goes to Commerce Critical, critical outside that window goes to Commerce Off-hours Critical, and warning splits the same way. A new Link down group opened on the afternoon of Oct 2 during London business hours, so that timeline should read Commerce Critical. A group that starts overnight London time lands on Off-hours Critical instead. It notified a schedule, waited, and moved on. Nobody's phone rang, because the rotation is fictional. Far-end peer alerts do not get their own group. Inhibition held the notification. BGP peer state change and SNMP device unreachable have groups, and they come and go as the condition clears.

**Do not:** move the EVV routes to Platform, Frontend, or Telescope, or send a test notification from **Senior Leadership On-Call**.

---

## 5. Investigations

**Say:** The alert told us the neighbor rejected the session. Analyze rule has Assistant read the rule, run its queries, and write what it finds. They do not paste anything. The button writes the investigation.

**Click:**

1. Open [Far-end peer rejected session](https://baef86.grafana.net/alerting/grafana/evv-far-end-peer-down/view).
2. At the top of the rule, click **More**, then **Analyze rule**. Leave the chat empty. In the path this is one guided step that walks both clicks.
3. While it runs, tell them what to look for. It says whether the alert is firing, and it names the device and the peers. It explains the query: a count of the reject lines, grouped by device and peer. Then it suggests changes to the query and the threshold. Those are suggestions. Leave the rule as it is. One suggestion says the hold-back in the summary is missing, because this rule cannot suppress a notification by itself. Tell them inhibition already does that, as a separate rule. The child stays firing, and the notification is what gets held.
4. If you have time for a second one, open **Link down** and click **Analyze rule** the same way. No pasted prompt.

**Do not** turn on alert-triggered investigations for all alerts. That would investigate the ecommerce template too.

---

## 6. The path after day one

Use this when they ask how PON customers get held by a failed uplink. The live SNMP poll cannot see those customers. The board is a mock spreadsheet loaded next to two real ports.

**Say:** Day one, the SNMP poll already knows the port and the peer, so those are the labels we inhibit on. The customers behind an OLT are not in that SNMP poll, and they do not have to be. A spreadsheet is enough to start, and later that sheet is the inventory system. You write two fields on every OLT, PON, and ONT: the router, `parent_device`, and the uplink, `parent_port`. Then the inhibit rule you already have holds everyone behind a down uplink, and grouping sends one notification for that uplink instead of one for each subscriber.

**Click:**

1. Open [EVV access enrichment](https://baef86.grafana.net/d/evv-access-enrichment). Read the three numbers that are on the screen. Do not quote a count from this script.
2. The wide table, **Access tree, SNMP poll rows plus inventory join**, is the mock spreadsheet. Say that out loud. The ports on `KNTPINLBS06` are from the SNMP poll. Every OLT, PON, and account number under them is a row we typed in, each marked with the port it hangs off. Walk one row from the port down to a subscriber so the room sees it is a list, not a topology diagram.
3. Open **Held by the down uplink**. Those are the rows behind whichever uplink is down.
4. Open **Still a ticket**. That is a subscriber whose uplink is up, so a broken modem is still its own ticket.

For you: the rows live in `local/fixtures/evvlab-access-enrichment.json`. Names match the lab (`KNTPINLBS06`, Adtran 6320, test E7). The customer rows are invented. If someone asks where the notification goes, it is one per uplink on the same Commerce rotation, and `ACCT-88004` is the one that still notifies.

---

## If something looks wrong

| What you see | What to do |
| --- | --- |
| Alert board stats are empty | Time range **Last 1 hour**. Datasources on the panels are prometheus-evvlab and loki-evvlab. |
| Far-end reject held is 0 | The 15-minute syslog window moved. Say the inhibit is on the peer IP and show the rule anyway. |
| SNMP peer not established is above 0 | Even better. That rule is the same `far_node` target, so the state-change log holds it too. |
| Device unreachable is quiet | `KNTPINLBR06` recovered. A router that stops answering is still a separate problem from a neighbor session in a bad state. |
| Assistant queries `grafanacloud-prom` or `tags_snmp_group` | Analyze rule reads the rule's own datasources (prometheus-evvlab `afzqa2cuhdwqod`, loki-evvlab `efzqc7y3kjbb4d`). If it wanders, type "use the datasources on this rule" in the chat. |
| Rule page shows **Error** and "Something went wrong when evaluating this alert rule" | The private datasource connect path to the EVV Mimir/Loki blipped (seen Oct 2 ~12:40 PT: `socks connect … 172.23.1.228:9009 … network unreachable`). It clears on its own within a few minutes. Reload. |
| No **Link down** group in IRM alert groups | A new one opened at 13:28 PT on Oct 2 and is on Commerce Critical. If it resolves again, open any Commerce GMA group with a network rule name. The lesson's Do it targets the Link down title and is skippable when that title is absent. Rules now use `execErrState: KeepLast`, so a datasource blip no longer resolves the pile. |
| IRM group title is not a rule name you expect | IRM names the pile after its newest alert, and the Commerce GMA grouping template is not per rule. Open the group and expand **Grouped alerts**. |
| Alert rules page looks like a tree, no group rows to expand | That is the new list (Grafana 13 default). Click the arrow at the left of **EVV Lab / network**, or the name to open the group page. The lesson text matches this view. |
| Someone wants a real notification | The alert groups in IRM are the real notification. Nobody's phone rings because the rotation is `example.com` users. Do not attach a real user to Commerce Primary in the room. |
| Enrichment board is empty | It queries grafanacloud-prom, not prometheus-evvlab. Re-run `python local/scripts/provision-evvlab-access-enrichment.py`. |
