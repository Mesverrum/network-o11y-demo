# ktranslate customer demo — SE talk track

**Stack:** [networko11ydev.grafana.net](https://networko11ydev.grafana.net/)  
**What this is:** a live look at network telemetry in Grafana Cloud, using the collector path customers can run today. A first-party Network product is still incoming.  
**How long:** about 15 minutes. If they want a full SolarWinds replacement plan or custom MIB work, pause and post in **#sme-network**. NCM / IPAM has a board now (NetBox + Ansible). **NetBox and Ansible are open-source third-party tools, not Grafana products** — say that before the board is on screen, every time. It is an example of Grafana working next to tools in their ecosystem, not something we implement, host, or sell.

**Run the demo from the learning path.** It has the spoken lines, the click steps, and the SolarWinds answers. You do not need this markdown open unless Pathfinder is down.

**Learning path:** https://networko11ydev.grafana.net/?doc=api:net-o11y-ktranslate-se-path — Help also lists it under Custom guides / My learning as **Network in Grafana Cloud**. Source: [`pathfinder/`](pathfinder/README.md).

---

## Before you join

Start on Architecture. After that, stay in the same window and use **Network Dashboards** at the top of each board. Set the time range to **Last 3 hours**.

| Stop | Link |
|------|------|
| Architecture | https://networko11ydev.grafana.net/d/ktranslate-architecture |
| Device Summary | https://networko11ydev.grafana.net/d/ktranslate-device-summary |
| Device Details | https://networko11ydev.grafana.net/d/ktranslate-device-details |
| Flow Summary | https://networko11ydev.grafana.net/d/ktranslate-flow-summary |
| Traceroute (NetPath equivalent) | https://networko11ydev.grafana.net/a/grafana-synthetic-monitoring-app/checks/7294 |

Make sure Device Summary is showing devices and recent data. If a dashboard is empty, you are probably on the wrong board or a very short time range.

---

## How to open

Most companies still keep application monitoring and network monitoring in separate tools. When something like checkout gets slow, the app team and the network team each open their own console and it turns into a debate about whose problem it is.

This demo is about putting the network in the same Grafana Cloud stack they already use for apps, logs, and traces. Same time range. Same dashboards. Same Assistant. An app or syseng person can ask whether they are actually hitting a network problem before they page a network SME. Network engineers are often engaged because the rest of the org doesnt know how to prove that there is not a network problem happening. So network engineers spend a lot of cycles on **mean time to innocence** instead of focusing on their work. SolarWinds cannot help with that, because the network data is stuck in a second product and lacks a way for the rest of the company to ask natural language questions about the network state.

---

## Click path

### Architecture (~1 min)

Start with the diagram.

Network devices already speak a few standard protocols: SNMP for hardware counters, NetFlow or sFlow for who is talking to whom, and syslog or traps when something happens on the box. **ktranslate** sits in front of that. It discovers devices on the network, figures out what each one is from its SNMP identity, polls the right MIBs, and also receives flows and traps. It sends all of that out as OTLP. Grafana Cloud stores it. Alloy can still be the component that forwards OTLP — it does not have to be the thing that knows a Cisco from a Fortinet.

They are not buying a second network-management product, and they are not paying per interface or node the way SolarWinds does. The value is one platform: the people who already live in Grafana can see the network without switching tools. When Grafana ships a first-party Network product, this still makes sense because the data is already OTLP.

### Device Summary (~5 min)

This is the fleet view. Walk the tabs in order.

| Tab | What to say |
|-----|-------------|
| **Overview** | How many devices we have, whether we are still collecting from them, and whether anything is already in a bad state. |
| **Traffic** | Which devices are moving the most traffic right now. |
| **Resources** | CPU and memory on the switches, the same kind of resource picture they are used to on servers. |
| **Interfaces** | The usual network ticket: a port is down, or error counters are going up. |
| **Routing** | BGP is how routers tell each other they can still reach a neighbor. If that session drops, it is a path problem, not an application bug. |
| **Events** | Syslog and traps from the devices. The graphs tell you the trend; the events tell you when something actually happened. |

Click a device name to open Details. That is the main handoff in the demo.

### Device Details (~4 min)

Stay on Overview, then open **Interfaces**. If the **Connections** tab has data, show one BGP neighbor. **Network Flow** on this board is often empty in this lab — that is expected. Use Flow Summary for the estate-wide view.

If someone opened a ticket on this device, this is the board they would land on: CPU, ports, errors, and the recent events for that one box. It is also the board an app or syseng person can open when they want to see if this box is why their service looks sick, without waiting for a network SME. It is a normal Grafana dashboard, so alerts, Explore, and drill-downs work the way they already expect.

### Flow Summary (~3 min)

Look at Conversations, then the Sankey. If the world map is empty, that is fine — private or internal addresses do not have a country.

SNMP provides metrics about the network hardware. Flow tells you which devices are talking to each other over that network. Together they let someone decide if the network is actually in the path of the problem, without opening a second tool.

### Close

The point is not a prettier network console. It is one platform. App and syseng teams can ask Assistant whether a down port, a BGP drop, or a noisy conversation is sitting under their service, and get an answer before they page the network SME. That is how you shrink **mean time to innocence**. Network people get fewer 2am “is it the network?” tickets. Everyone else stops waiting on a second login.

Assistant can also help draft a rule from a panel they are looking at, or tighten a noisy one. SolarWinds is years behind on that kind of investigation and alert-tuning workflow.

A switch can page the same way a service does. Alerts and Explore are the same tools they already use.

---

## Words they will use

| They say | What that means |
|----------|-----------------|
| SNMP | Periodic asks to each device for counters — CPU, ports, BGP, and so on. |
| Trap / syslog | The device sends an event when something happens: a link goes down, a neighbor drops, someone changes config. |
| NetFlow / NTA | Records of conversations: who talked to whom, and how much data moved. |
| Interface | A port on the device. |
| BGP | The protocol routers use to stay in sync about reachability. |
| NetPath | A traceroute that runs over and over from a probe you control. In Grafana that is Synthetic Monitoring. |
| NPM | SolarWinds’ device and interface monitoring. Summary + Details here. |
| NMS | Their current network monitor, usually SolarWinds. |
| Mean time to innocence | How much time network engineers spend proving it is not the network, because the rest of the org cannot ask that in their own tools. |

---

## If they name a SolarWinds module

| They have | Show | What to tell them |
|-----------|------|-------------------|
| **NPM** | Summary + Details | Device and port health, in Grafana. |
| **NTA** | Flow Summary | Traffic conversations in the same UI. They do not need a second product licence. |
| **Log Analyzer / Kiwi / traps** | **Events** tab | Device logs sit next to the metrics, with the same time range. |
| **NetPath / IP SLA ping** | [This traceroute check](https://networko11ydev.grafana.net/a/grafana-synthetic-monitoring-app/checks/7294) | Hops from Ohio and North Virginia to `grafana.com`. |
| **Advanced Alerts** | Grafana Alerting | Rules run on the same queries as the dashboards. Assistant can help write or tune them. IRM if they also want on-call. |
| **PerfStack** | Explore or dashboard variables | They can overlay the series they care about. |
| **NCM / IPAM** | **NetBox + Ansible — change management (NCM, third-party tools)** board | Lead with: **NetBox and Ansible are not Grafana products** — open-source tools the customer runs. The board is an integration example. NetBox is the source of truth, Ansible pushes it, Grafana shows every change next to the blast radius. Press a trigger link (it runs an Ansible playbook on the lab host, not a Grafana feature) if they want to see a change go badly. |
| **SAM / wireless** | Skip it | Different project. Post in **#sme-network**. |

---

## Questions that come up

**“Is this Kentik?”**  
ktranslate started at Kentik and is open source. Grafana Cloud is what you are showing. This is not a Kentik licence.

**“When is Grafana’s own network product?”**  
It is on the roadmap. This is what we recommend until then, and it is not throwaway work — the devices still speak SNMP, flow, and syslog, and Grafana still stores OTLP.

**“Why not just Alloy `snmp_exporter`?”**  
Alloy’s SNMP exporter is a poller. You give it a target list and module names, and you already have to know every box and which MIBs to walk.

That is not usually where a SolarWinds shop is starting. They need to find devices, tell a Cisco from a Fortinet without maintaining a spreadsheet, poll the right counters, and also get traps and flow. ktranslate does that in one strategy:

| Need | Alloy SNMP exporter | ktranslate |
|------|---------------------|------------|
| Finding devices | You keep the list | It can scan a range or a credential group |
| Identifying the vendor / OS | You choose the module | It reads `sysObjectID` and applies a vendor profile |
| SNMP polling | Yes | Yes, driven by that profile |
| Traps | Separate work | The same collector that polls can listen for traps |
| Flow and syslog | Separate work | Included in the same approach |

If the fleet is small and already well documented, Alloy SNMP is enough. If they are trying to replace NPM and NTA, ktranslate is the shorter path. Alloy can still forward the OTLP either way. Those are different jobs.

**“Will this work on Cisco / Arista / Fortinet / Palo?”**  
Yes. Each platform has an SNMP profile. What you are looking at is live hardware, not screenshots. Unusual or very old gear might need a profile added, which is implementation work, not a new product.

**“We have UnDPs.”**  
Those custom OIDs become part of a profile and a normal Grafana panel. You do it once for that device type, not once per box.

**“We poll every 5 minutes. Can you go faster?”**  
Yes. These dashboards are updating about once a minute. Polling much faster than that can put real load on the device. If they need to know the moment something breaks, traps and syslog are the better signal.

**“Where do I see interface utilization, errors, or discards?”**  
Device Summary → Interfaces, then Device Details → Interfaces. Same counters they already know, and the syslog for that device is on the same board.

**“What about fans, power supplies, temperature?”**  
The Hardware tab, when that vendor’s profile includes those sensors. If a device does not show them, that MIB is not on the box — the dashboard is not missing a panel by accident.

**“A BGP neighbor dropped at 14:32.”**  
Device Details → **Connections** for session state. **Events** for the syslog in that same window. Device Summary still has a **Routing** tab if you are on the fleet view.

**“Where is NetPath?”**  
Open the [traceroute check](https://networko11ydev.grafana.net/a/grafana-synthetic-monitoring-app/checks/7294). That is the same idea: a probe you place, a hop list, and latency along the path. They can put private probes in their own sites the way they placed NetPath agents. The Flow Sankey is the NTA view (who talked to whom), not traceroute.

**“Can I see top talkers?”**  
Flow Summary → Conversations or Sankey.

**“We get trap storms. We also use parent/child alerts and Unmanage.”**  
Traps show up as logs. You can alert on volume, and you can suppress child alerts when the parent link is already down. Maintenance windows are silences in Grafana Alerting. It is not a copy of the Orion calendar, but the operations are there.

**“How do we tag site or role, like custom properties?”**  
Those become labels on the metrics. Later, the usual source of truth is NetBox — an open-source third-party IPAM / DCIM tool, not a Grafana product — so the CMDB and the dashboards do not drift apart.

**“We use NCM and IPAM. What replaces that?”**  
Say this before anything is on screen: "Nothing I am about to show you for NCM or IPAM is a Grafana product. NetBox is an open-source IPAM / DCIM tool from NetBox Labs. Ansible is Red Hat's open-source automation tool. You run them — many of you already do. What I am showing is how Grafana works next to them." Then open **NetBox + Ansible — change management (NCM, third-party tools)**; the top-left panel repeats that disclaimer, leave it visible.

Walk the rows and name the owner each time. **NetBox (third-party)** holds the IPAM, racks, roles, cables and circuits — the top row is Grafana reading its REST API with the Infinity datasource. **Ansible (third-party)** pushes that intent plus a git repo to the fabric every 15 minutes and checks for drift every 5 — the middle row is Ansible's runs shipped to Grafana as OTLP logs and metrics. The bottom row is **the Grafana part**: the run log, the diff, the NetBox journal entry, and the interface / BGP panels on the same time axis. A clean golden run changes nothing.

There are two stories on this board. Do not fold them together. **Bad Ansible change:** once an hour a playbook commits a ticket that goes wrong — a typo takes the wrong port down, or a peer-AS fat-finger drops a BGP session — and golden config remediates it a few minutes later. **CLI edit:** on a different cadence someone types a new description on `leaf2` from the CLI. No playbook ran. Drift flags the device and the port stays up. Golden config puts the NetBox description back. If they want one live, press the matching link and say which one it is. The Ansible button is a playbook on the lab host (lab plumbing, not a Grafana feature). The CLI button is `sr_cli` on the box, also not a Grafana feature.

Backups and compliance reports stay in NetBox + git (Oxidized / Nautobot Golden Config are the usual partners — also not Grafana). If they ask "do you support NetBox / Ansible?": Grafana reads any REST API with Infinity and ingests OTLP from anything, but we do not ship, support, or configure either tool. Implementing them is a partner or services conversation — post in **#sme-network**. We are showing the big tent, not selling an NCM.

**“We cannot turn NPM off.”**  
They should not, at first. Run this next to SolarWinds. Start with a small set of devices they know well, compare the numbers, then widen. Move flows and logs first if they want a low-risk cutover. The easier internal story is “we are adding observability,” not “we are ripping out NPM this quarter.”

**“Can Grafana Assistant actually use this?”**  
Yes. That is the point of putting the network on the same platform. App and syseng teams can ask Assistant if they are hitting a network problem before they page the person who owns the routers. Network SMEs get fewer drive-by tickets. People also use it to draft or adjust alerts from the panel in front of them. SolarWinds does not have an equivalent. If they want to see it live, open Assistant on Device Details or Flow Summary and ask something concrete, like what is using bandwidth or whether any interfaces on this device look unhealthy. You do not need a scripted demo for that.

**“Our dashboards are already green. Why switch?”**  
They get one platform instead of two consoles and a Slack argument. App and syseng can check the network themselves, which is what people mean when they talk about mean time to innocence. Assistant can take that data into RCA and alert work, which SolarWinds is years behind on. Pricing is based on what they ingest, not on how many interfaces they added this year. The Grafana skills transfer to the rest of the estate.

**Cost?**  
Network devices vary significantly, but across a whole estate an average of 1000 series per network device usually gets you in the right range. One major exception is wireless access points, each AP does NOT create 1000 series, usually just a couple hundred if you bother to collect SNMP from them at all. This is a place where we usually want to look at a big tent data source strategy rather than polling each AP. Almost all wireless solutions are sold with a native monitoring built in, so connecting to the Meraki API via our marketplace partner's plugin https://grafana.com/grafana/plugins/crestdata-ciscomeraki-datasource/ or via Infinity, for very price sensitive teams, can be a better strategy than trying to duplicate all the data they already paid Meraki to collect.

Another facet to consider around cost is that Grafana is a fully managed SaaS with SLAs. Compared to self hosted tools like SolarWinds or Nagios you don't have to run large database servers with expensive SQL Server licenses and you arent responsible for keeping those servers up to date. You can often uncover a lot of pain asking how much effort goes into executing their upgrade cycles, or how long have they just avoided doing upgrades. Complaints about poor performance and unstable servers that nobody wants to touch are extremely common in the self hosted network world.

---

## When to post in #sme-network

Anything past this walkthrough: a full replacement plan, an NCM / IPAM implementation beyond the NetBox + Ansible board (those are third-party tools — we do not implement them), wireless / SD-WAN / voice, a large custom MIB library, collector sizing, or importing a huge SolarWinds alert pack. Write it down and post in **#sme-network**.
