# Ansible runner for the network-o11y lab (NetBox inventory + nokia.srlinux over JSON-RPC).
#
# Build (on the lab host):  docker build -t srl-local/ansible-runner local/ansible
# Run:                      docker run --rm --network host -v $PWD/local/ansible:/work \
#                             -e NETBOX_URL -e NETBOX_TOKEN srl-local/ansible-runner \
#                             ansible-playbook playbooks/golden-config.yml
#
# runner.py wraps this so results reach Alloy (OTLP) and the NetBox journal.
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    ANSIBLE_CONFIG=/work/ansible.cfg \
    ANSIBLE_COLLECTIONS_PATH=/usr/share/ansible/collections

RUN pip install "ansible-core>=2.17,<2.19" pynetbox requests jmespath netaddr packaging pytz

RUN ansible-galaxy collection install -p /usr/share/ansible/collections \
      ansible.utils ansible.netcommon ansible.posix netbox.netbox nokia.srlinux \
 && ansible-galaxy collection list

WORKDIR /work
