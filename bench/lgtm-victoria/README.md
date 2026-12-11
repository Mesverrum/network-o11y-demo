# LGTM vs Victoria bench

Isolated comparison of VictoriaMetrics, VictoriaLogs, and VictoriaTraces against Mimir, Loki, and Tempo. It has its own VPC, EC2 instance, and S3 bucket. It does not attach to the network lab.

`DIFFERENCES.md` is copied into every report. Read that before treating a typical row as the same architecture on both sides. The short version: baseline is replication factor 1. The second profile is replication factor 3, which is Mimir's documented default (write quorum 2 of 3). Victoria metrics waits for all 3 vmstorage nodes. VictoriaLogs and VictoriaTraces have no replication factor, so vlagent and vtagent write three full copies. Tempo's typical row is still one process plus S3, not replication factor 3.

## Run

From the repo root, on the Windows host:

```text
python bench/lgtm-victoria/ssm_launch.py
```

That checks `aws sts get-caller-identity --profile mvr` and does not open a browser. If the profile is logged in, it applies `terraform/stack-bench` (VPC `10.90.0.0/16`, `m6i.4xlarge`, two 100 GB gp3 data disks, bucket `stack-bench-<account>`), copies this directory to the instance, and runs `run_bench.py --mode quick`.

`python bench/lgtm-victoria/ssm_launch.py --mode smoke` is a 10 second pass to see whether the processes accept the payloads.

Tear the instance down when the report is in hand. The default type is a 16 vCPU box and it keeps billing until destroy:

```text
python bench/lgtm-victoria/ssm_launch.py --destroy
```

Results land in `bench/lgtm-victoria/results/report.md` and in `s3://<bucket>/results/latest/`.

## Layout

| Path | Role |
|---|---|
| `compose/victoria-*.yml` | RF=1 baseline, then RF=3 vmstorage plus vlagent/vtagent to three copies |
| `compose/lgtm-*.yml` | single process baseline, then Mimir RF=3, Loki simple-scalable RF=3, Tempo monolithic S3 |
| `generator/` | one paced client for remote-write protobuf and OTLP JSON |
| `run_bench.py` | one stack at a time, health, ingest, query, disk and S3 sizes |
| `report.py` | markdown. It does not invent a winner |
