Two profiles run on the same host, one stack at a time.

Baseline is replication factor 1. One local copy. That is the first comparison.

Typical is replication factor 3. That is Mimir's documented ingester default, and a write succeeds when a quorum of 2 ingesters accept it, not when all 3 have. Sources: [Mimir configuration parameters](https://grafana.com/docs/mimir/latest/references/configuration-parameters/) (`ingester.ring.replication_factor` default 3) and [Mimir hash rings](https://grafana.com/docs/mimir/latest/references/architecture/hash-ring/). Loki's production compose and the HA Helm example also set `replication_factor: 3` ([loki.yaml](https://github.com/grafana/loki/blob/main/production/docker/config/loki.yaml), [monolithic Helm](https://grafana.com/docs/loki/latest/installation/helm/install-monolithic/)).

## Metrics

Victoria baseline is vminsert, vmselect, and one vmstorage (`replicationFactor=1`) on disk A. Typical adds vmstorage on disks B and C, and both vminsert and vmselect run with `-replicationFactor=3`. vmselect also sets `-dedup.minScrapeInterval=1ms`, which VictoriaMetrics requires when replication is above 1 so a query does not count the same sample three times. vminsert returns an error unless `replicationFactor` storage nodes accept the write, so with three healthy nodes the client waits for the slowest one. Mimir's client waits for 2 of 3. That is a real latency difference, not a bench mistake. CPU and disk still include all three copies on both sides.

Mimir baseline is one process, replication factor 1, blocks on the local filesystem. Typical is three Mimir processes (distributor, ingester, querier, query-frontend, store-gateway, compactor), replication factor 3, memberlist between them, WAL on disks A, B, and C, and blocks uploaded to S3. All three include the compactor target; Mimir is supposed to elect one. Ingest hits only `mimir-a`.

Victoria's three copies are three EBS volumes on this same instance. They die with the host. Mimir's S3 copy survives the host after a block flush. The unflushed WAL does not. Mimir's own zone-aware guidance is three availability zones for replication factor 3. This bench is one zone. It does not prove a zone loss.

## Logs

VictoriaLogs has no `-replicationFactor`. Typical logs are vlagent writing a full copy to three independent victoria-logs processes (`-remoteWrite.url` ending in `/insert/native`), one per disk. Queries go to replica A. Replicas B and C are checked only to show the copies landed. Adding the three counts would triple-count. vlagent's CPU is included in the logs core total.

Loki typical is simple-scalable: three write processes, one read, one backend, `replication_factor: 3`, memberlist, WAL on the three disks, chunks and index in S3. The query path is the read target. Ingest goes to `loki-write-a` only.

Baseline logs are the single-process installs. Their cluster modes do not mean "one copy".

## Traces

VictoriaTraces has the same shape as logs: vtagent writing three full copies. Queries are LogsQL, not TraceQL.

Tempo in this bench stays one monolithic process. Baseline is local disk. Typical is the same process with S3. That is not replication factor 3. Tempo's classic multi-ingester installs use replication factor 3, and the current microservices path adds Kafka. Neither is deployed here, because matching it would add a bus Victoria does not have. Do not read the typical traces row as a matched replication-factor comparison.

## What was forced to match

Same instance type, three identical gp3 disks (size, IOPS, throughput), 7 day retention, the same generator payloads, the same offered rates, and one stack at a time. Metrics baseline is cluster-shaped replication factor 1 on both sides, so the typical step is the move from 1 copy to 3, not single-binary versus microservices. Image tags are the OSS pins in `images.env`.

Every bench container runs as root so the LGTM images (uid 10001) can write the host disks. That is a permission workaround. It is not a change to the replication path.

Grafana itself is not a storage engine and is not in this bench.

## What this host cannot prove

Loss of an availability zone, loss of the instance, the WAL loss window, or Grafana Cloud multi-tenant behavior. This instance is not the network lab.
