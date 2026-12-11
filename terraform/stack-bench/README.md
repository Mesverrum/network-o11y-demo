# stack-bench

VPC, one EC2 instance, three matching gp3 data disks, and one S3 bucket for the LGTM vs Victoria comparison in `bench/lgtm-victoria`. No ingress. SSM only. The security group does not peer with the network lab.

`lab_enabled=false` removes the instance, volumes, and bucket objects via the launch script. Apply and destroy go through `bench/lgtm-victoria/ssm_launch.py`.
