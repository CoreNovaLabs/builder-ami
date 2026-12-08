#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS_FILE = ROOT / "products.yaml"
PRODUCTS_FILE_ENV = "CORENOVA_PRODUCTS_FILE"


def fail(message: str, code: int = 1) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def products_file() -> Path:
    configured = os.environ.get(PRODUCTS_FILE_ENV)
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = ROOT / path
        return path
    return PRODUCTS_FILE


def is_placeholder_entity(entity_id: str | None) -> bool:
    return not entity_id or entity_id in {"pending", "pending-create", "draft", "new"}


def load_config() -> dict[str, Any]:
    path = products_file()
    with path.open("r", encoding="utf-8") as fh:
        config = yaml.safe_load(fh)
    products = config.get("products") or []
    keys = [p["key"] for p in products]
    titles = [p["title"] for p in products]
    accepted_titles = []
    for product in products:
        aliases = product.get("accepted_live_titles", [])
        if not isinstance(aliases, list):
            fail(f"accepted_live_titles must be a list for {product['key']} in {path}")
        accepted_titles.extend(aliases)
    entities = [
        p.get("entity_id")
        for p in products
        if not is_placeholder_entity(p.get("entity_id"))
    ]
    for label, values in (("key", keys), ("title", titles), ("entity_id", entities)):
        if len(values) != len(set(values)):
            fail(f"duplicate product {label} in {path}")
    all_titles = titles + accepted_titles
    if not all(isinstance(title, str) and title for title in all_titles):
        fail(f"product titles and accepted_live_titles must be non-empty strings in {path}")
    if len(all_titles) != len(set(all_titles)):
        fail(f"duplicate product title or accepted_live_title in {path}")
    if path.resolve() == PRODUCTS_FILE.resolve() and len(products) != 15:
        fail(f"expected exactly 15 allowlisted products, found {len(products)}")
    return config


def product_by_key(product_key: str) -> dict[str, Any]:
    config = load_config()
    for product in config["products"]:
        if product["key"] == product_key:
            product = dict(product)
            product["_aws"] = config["aws"]
            return product
    allowed = ", ".join(p["key"] for p in config["products"])
    fail(f"product key {product_key!r} is not allowlisted. Allowed: {allowed}")


def product_instance_types(product: dict[str, Any]) -> list[str]:
    instance_types = product.get("instance_types")
    if instance_types:
        return list(instance_types)
    return [product["recommended_instance_type"]]


def run_aws(args: list[str], *, json_output: bool = True) -> Any:
    cmd = ["aws", *args]
    try:
        output = subprocess.check_output(cmd, text=True)
    except subprocess.CalledProcessError as exc:
        fail(f"AWS command failed: {' '.join(cmd)}\n{exc}")
    if json_output:
        return json.loads(output)
    return output.strip()


def assert_marketplace_product(product: dict[str, Any]) -> dict[str, Any]:
    entity = run_aws(
        [
            "marketplace-catalog",
            "describe-entity",
            "--catalog",
            product["_aws"]["marketplace_catalog"],
            "--entity-id",
            product["entity_id"],
            "--output",
            "json",
        ]
    )
    details = entity.get("DetailsDocument") or json.loads(entity["Details"])
    title = details.get("Description", {}).get("ProductTitle")
    expected_titles = [product["title"], *product.get("accepted_live_titles", [])]
    if title not in expected_titles:
        fail(
            "Marketplace entity/title mismatch for "
            f"{product['key']}: expected one of {expected_titles!r}, got {title!r}"
        )
    return {"entity": entity, "details": details}


def latest_version(details: dict[str, Any]) -> dict[str, Any]:
    versions = details.get("Versions") or []
    if not versions:
        fail("Marketplace product has no versions")
    return versions[-1]


def version_title() -> str:
    from datetime import datetime, timezone

    return "v" + datetime.now(timezone.utc).strftime("%Y%m%d")


def usage_instructions(product: dict[str, Any], ami_id: str) -> str:
    if product.get("profile") == "eks-admin-bastion":
        return eks_admin_bastion_usage(product, ami_id)
    if product.get("profile") == "gpu-ubuntu":
        return gpu_ubuntu_usage(product, ami_id)
    if product.get("profile") == "ai-inference":
        return ai_inference_usage(product, ami_id)
    if product.get("profile") == "vllm-inference":
        return vllm_inference_usage(product, ami_id)
    if product.get("profile") == "whisper-stt":
        return whisper_stt_usage(product, ami_id)
    if product.get("profile") == "strata-inference":
        return strata_inference_usage(product, ami_id)

    checks = [
        "systemctl is-active rsyslog",
        "systemctl is-active chronyd || systemctl is-active chrony",
        "sudo sshd -T | grep -E 'permitrootlogin|passwordauthentication'",
    ]
    if product["operating_system_name"] in {"AMAZONLINUX", "CENTOS", "OTHERLINUX"}:
        checks.append("sudo systemctl is-active firewalld")
    if product["layout"].startswith("lvm"):
        checks.extend(["sudo lvs", "findmnt /tmp /var /home || true"])
    check_block = "\n".join(checks)

    return f"""**Overview**

{product["title"]} is a hardened EC2 AMI built by CoreNova Intelligence Limited for production use. The AMI does not expire and does not disable features based on time, user count, or instance count.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace, then launch in us-east-1.
2. Select an instance type compatible with {product["architecture"]}.
3. Select your EC2 SSH key pair. Password login is disabled.
4. Restrict inbound TCP 22 to trusted administrator IP ranges.
5. Review EC2 instance, EBS, data transfer, and AWS Marketplace software charges before launch.

**First connection**

ssh -i your-key.pem {product["ssh_username"]}@YOUR_PUBLIC_IP

**Post-launch health verification**

{check_block}

Expected SSH settings:
permitrootlogin no
passwordauthentication no

Also verify EC2 instance status checks in the Amazon EC2 console.

**Sensitive data and credentials**

The AMI does not include hardcoded passwords, private keys, AWS credentials, or customer data. Customer-created keys and workload data remain in the buyer's AWS account. Linux system logs are stored under /var/log unless the buyer changes operating-system defaults.

**Encryption**

The Marketplace source AMI uses unencrypted EBS snapshots as required for AWS Marketplace AMI ingestion. Buyers can launch or copy the AMI with encrypted EBS volumes according to their own AWS account policy.

**Service quotas and costs**

This AMI uses standard EC2, EBS, networking, and AWS Marketplace software billing. Request quota increases through AWS Service Quotas if the account lacks enough EC2 instances, vCPUs, Elastic IPs, or EBS capacity. AWS infrastructure charges are billed separately by AWS.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/

Include AWS Region, AMI ID, EC2 Instance ID, instance type, and steps to reproduce."""


def vllm_inference_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a hardened Ubuntu 24.04 LTS GPU inference AMI built by CoreNova Intelligence Limited. It launches a private, OpenAI-compatible vLLM endpoint inside your AWS VPC with auto-generated Bearer API key authentication, optional persistent EBS model cache, and configurable idle GPU auto-stop.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or multi-GPU instances.
2. Note: New AWS accounts have a default GPU (G/P) vCPU quota of 0; request a quota increase in Service Quotas if launch fails with VcpuLimitExceeded.
3. Optional: attach a secondary EBS volume for persistent model cache (auto-mounted at /var/lib/vllm/models on first boot).
4. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.

**Quick start**

sudo corenova-vllm-ctl status
sudo corenova-vllm-ctl show-key
sudo corenova-vllm-ctl set-model Qwen/Qwen2.5-7B-Instruct
sudo corenova-vllm-ctl set-idle-stop 30

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""


def whisper_stt_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a private, OpenAI-compatible Speech-to-Text API AMI powered by faster-whisper on Ubuntu 24.04 LTS. All audio stays inside your AWS VPC with zero external egress. Automatically accelerates with NVIDIA CUDA (float16) on GPU instances and falls back to int8 on CPU instances.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or CPU instances (t3.xlarge / m6i.xlarge).
2. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.
3. Retrieve the auto-generated Bearer API key and verify /health.

**Quick start**

sudo corenova-whisper-ctl status
sudo corenova-whisper-ctl show-key
sudo corenova-whisper-ctl set-model large-v3-turbo
sudo corenova-whisper-ctl set-idle-stop 30

Optional S3 batch mode: set S3_INPUT_BUCKET and S3_OUTPUT_BUCKET in /etc/corenova/whisper.env and attach an IAM role with S3 read/write permissions.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""


def release_notes(
    product: dict[str, Any],
    ami_id: str,
    source_ami_id: str | None = None,
    release_version: str | None = None,
) -> str:
    effective_version = release_version or version_title()
    if product.get("profile") == "eks-admin-bastion":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

This release adds the Identity Relay and Audited Workstation deployment modes
while retaining the standalone AMI delivery option for compatibility.

Baseline:
- Amazon Linux 2023 hardened base with current upstream security updates at build time.
- SSH key-only access, root login disabled, auditd, rsyslog, chrony, firewalld, and AIDE baseline.
- Amazon SSM Agent enabled for Session Manager access.
- Non-root corenova-operator Run As account and read-only corenova-eks-doctor diagnostics.
- EKS administration tools installed: AWS CLI v2, kubectl multi-version selector, Helm, eksctl, k9s, kubectx, kubens, jq, and yq.
- EKS helper scripts and starter IAM / Access Entry examples installed under /opt/corenova/eks; buyers must review and scope them.
- Cloud-init cleaned before image capture.
- Marketplace checks require unencrypted EBS snapshots and no existing product codes.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)

Security note: Identity Relay keeps EKS authorization on each operator identity.
Audited Workstation streams standard shell sessions to CloudWatch Logs but uses
a shared EC2 role. Session Manager cannot log port-forwarded session contents.
Keep inbound SSH closed unless your organization explicitly requires fallback."""

    if product.get("profile") == "gpu-ubuntu":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

This release rebuilds the AMI with the standardized CoreNova builder-ami pipeline.

Stack:
- Ubuntu 22.04 LTS with latest upstream security updates at build time.
- SSH key-only access, root login disabled, auditd, rsyslog, chrony.
- UFW firewall baseline with SSH allowed.
- Automatic security updates via unattended-upgrades.
- NVIDIA driver (LTS branch 580) and CUDA 12.4 toolkit installed: compiler and compute libraries.
- Driver kernel modules are built with DKMS at image build time and load on GPU instance launch (nvidia-smi ready).
- Cloud-init cleaned before image capture.
- Marketplace checks require unencrypted EBS snapshots and no existing product codes.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)

Compliance note: This image provides a hardened baseline. Buyers should run their own compliance validation for their regulatory requirements."""

    if product.get("profile") == "vllm-inference":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

Stack:
- Ubuntu 24.04 LTS hardened baseline (SSH key-only, root login disabled, UFW, auditd, unattended-upgrades).
- NVIDIA driver (LTS branch 580) + CUDA 12.6 toolkit + Docker Engine + NVIDIA Container Toolkit.
- vLLM OpenAI-compatible inference server (Apache-2.0) managed via systemd (corenova-vllm.service).
- Auto-generated Bearer API key on first boot (/etc/corenova/vllm-api-key), Caddy reverse proxy, and /health GPU status endpoint.
- Optional secondary EBS volume auto-mount at /var/lib/vllm/models and configurable idle GPU auto-stop (corenova-vllm-ctl set-idle-stop).
- No model weights, secrets, or keys are baked into the AMI.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)"""

    if product.get("profile") == "whisper-stt":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

Stack:
- Ubuntu 24.04 LTS hardened baseline (SSH key-only, root login disabled, UFW, auditd, unattended-upgrades).
- NVIDIA driver (LTS branch 580) + CUDA 12.6 toolkit + faster-whisper (MIT) + FastAPI OpenAI-compatible audio server.
- Auto-detects NVIDIA GPU (float16) with seamless CPU fallback (int8) on CPU instances.
- OpenAI-compatible /v1/audio/transcriptions and /v1/audio/translations (json, text, srt, vtt, verbose_json) + /health endpoint.
- Optional in-VPC S3 batch transcription worker (corenova-whisper-s3.timer) and configurable idle GPU auto-stop.
- No model weights, secrets, or keys are baked into the AMI.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)"""

    if product.get("profile") == "strata-inference":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

Stack:
- Ubuntu 24.04 LTS hardened baseline (SSH key-only, root login disabled, UFW, auditd, unattended-upgrades).
- NVIDIA driver 580 + CUDA 12.6 toolkit + Docker Engine + NVIDIA Container Toolkit.
- Pre-pulled Strata Inference Engine (MIT, v0.2.29-cuda13) managed via systemd (corenova-strata.service) for heterogeneous GPU + RAM + NVMe MoE inference.
- Dual OpenAI-compatible (/v1/chat/completions) and Anthropic-compatible (/v1/messages) APIs with auto-generated Bearer/x-api-key authentication.
- Automatic EC2 NVMe Instance Store / secondary EBS mounting at /var/lib/strata, S3 private model sync support, Caddy reverse proxy (optional one-command TLS), /healthz GPU/RAM status page, and idle GPU auto-stop.
- No model weights, secrets, or keys are baked into the AMI.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)"""

    if product.get("profile") == "ai-inference":
        source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
        return f"""{product["title"]}

Version: {effective_version}

This release rebuilds the AMI with the standardized CoreNova builder-ami pipeline.

Stack:
- Ubuntu 22.04 LTS with latest upstream security updates at build time.
- SSH key-only access, root login disabled, auditd, rsyslog, chrony.
- UFW firewall baseline: SSH and HTTPS allowed; AI engine ports bound to localhost only.
- NVIDIA driver (LTS branch 580) and CUDA 12.4 toolkit; DKMS modules load on GPU instance launch.
- Docker Engine with the NVIDIA container toolkit and GPU runtime preconfigured.
- Open WebUI v0.11.3 and Ollama v0.33.3 start automatically on first boot via Docker Compose; optional vLLM v0.29.0 profile included.
- nginx TLS endpoint (self-signed certificate; buyers can replace /opt/corenova/ai/certs).
- Amazon CloudWatch Agent installed and enabled (requires an instance profile with CloudWatch Logs permissions).
- First-boot bootstrap seeds the Open WebUI admin account (admin@local.host, password = EC2 Instance ID).
- Optional models EBS volume is mounted at /mnt/models on first boot.
- Cloud-init cleaned before image capture.
- Marketplace checks require unencrypted EBS snapshots and no existing product codes.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)

Security note: The AMI contains no hardcoded passwords, private keys, AWS credentials, or model artifacts. The admin password is derived from the buyer's own EC2 Instance ID at first boot."""

    source_line = f"\nSource AMI: {source_ami_id} (us-east-1)" if source_ami_id else ""
    return f"""{product["title"]}

Version: {effective_version}

This release rebuilds the AMI with the standardized CoreNova builder-ami pipeline.

Baseline:
- Latest available upstream OS packages at build time.
- SSH key-only access, root login disabled.
- auditd, rsyslog, chrony, and AIDE baseline.
- Firewall baseline with SSH allowed.
- Automatic security update service enabled where supported.
- Cloud-init cleaned before image capture.
- Marketplace checks require unencrypted EBS snapshots and no existing product codes.

Architecture: {product["architecture"]}
Storage layout: {product["layout"]}
Filesystem: {product["filesystem"]}{source_line}
AMI: {ami_id} (us-east-1)

Compliance note: This image provides a hardened baseline and validation artifacts. Buyers should run their own compliance validation for their regulatory requirements."""


def eks_admin_bastion_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is an Amazon Linux 2023 EKS administration bastion AMI built by CoreNova Intelligence Limited.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Recommended launch model**

For versions that display CloudFormation delivery options in AWS Marketplace,
choose Identity Relay for per-user EKS authorization or Audited Workstation for
a streamed administrative shell. AWS Marketplace opens CloudFormation directly.

For the standalone AMI compatibility path:

1. Subscribe in AWS Marketplace, then launch in the supported Region.
2. Place the instance in a private subnet where it can reach AWS APIs.
3. Attach AmazonSSMManagedInstanceCore and only reviewed, scoped EKS permissions.
4. Keep inbound SSH closed and use AWS Systems Manager Session Manager.
5. Review AWS infrastructure, logging, networking, and software charges.

**First connection with Session Manager**

Install AWS CLI v2 and the Session Manager plugin on the operator workstation.

aws ssm start-session --target YOUR_INSTANCE_ID

**Optional SSH fallback**

The standalone launcher requires a security-group recommendation, limited here
to private RFC1918 sources. Remove inbound TCP 22 when using Session Manager. If
SSH fallback is required, select a key pair and allow only trusted admin CIDRs.

ssh -i your-key.pem {product["ssh_username"]}@YOUR_PRIVATE_IP

**EKS setup**

aws eks update-kubeconfig --region YOUR_REGION --name YOUR_CLUSTER_NAME
kubectl auth can-i get pods --namespace YOUR_NAMESPACE
kubectl get pods --namespace YOUR_NAMESPACE
corenova-eks-check
corenova-eks-doctor --cluster YOUR_CLUSTER_NAME --region YOUR_REGION

**Installed tools**

AWS CLI v2, SSM Agent, multiple kubectl clients, Helm, eksctl, k9s, kubectx,
kubens, jq, yq, git, tmux, and troubleshooting utilities are included. Review
and scope the IAM and EKS Access Entry examples under /opt/corenova/eks.

**Post-launch local diagnostics**

systemctl is-active amazon-ssm-agent
systemctl is-active rsyslog
systemctl is-active chronyd
sudo sshd -T | grep -E 'permitrootlogin|passwordauthentication'
corenova-eks-check

Expected SSH settings are permitrootlogin no and passwordauthentication no.

**Security boundaries**

The AMI has no hardcoded passwords, private keys, AWS credentials, kubeconfigs,
or customer data. Buyer-created credentials and data remain in the buyer account.

Anyone who can start a shell on this host can use its shared EC2 instance-role credentials and inherits that role's EKS permissions. Treat Session Manager access as a trusted-administrator boundary; the AMI does not provide per-user EKS identity isolation.

Identity Relay instead keeps EKS permissions on the operator identity. Session
Manager cannot record port-forwarded content; use Audited Workstation when
recorded shell commands are required.

**Encryption**

The Marketplace source uses unencrypted snapshots for ingestion. Buyers can
launch or copy it with encrypted EBS volumes under their account policy.

**Service quotas and costs**

Check regional EC2, Systems Manager, and EKS quotas before launch. EC2, EBS,
networking, logging, data transfer, and Marketplace software are billed separately.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/en/support/

Include Region, AMI and Instance IDs, instance type, EKS version, command output,
and reproduction steps."""


def gpu_ubuntu_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} - security-hardened GPU compute AMI for Ubuntu 22.04 LTS (x86_64) built by CoreNova Intelligence Limited.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace, then launch in us-east-1.
2. Instance type: {product["recommended_instance_type"]}, g5.xlarge, p3.2xlarge, or another NVIDIA GPU instance type.
3. Key pair: select your EC2 SSH key. Password login is disabled.
4. Security group: allow inbound TCP 22 from your administrator IP only.

**First connection**

ssh -i your-key.pem {product["ssh_username"]}@YOUR_PUBLIC_IP

**Post-launch verification**

nvidia-smi
Expected: shows the NVIDIA driver version and GPU(s). Driver modules load on first boot.
systemctl is-active auditd chrony rsyslog
sudo systemctl is-active ufw

**Sensitive data and credentials**

The AMI does not include hardcoded passwords, private keys, AWS credentials, or customer data.

**Encryption**

The Marketplace source AMI uses unencrypted EBS snapshots as required for AWS Marketplace AMI ingestion. Buyers can launch or copy the AMI with encrypted EBS volumes according to their own AWS account policy.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/

Include AWS Region, AMI ID, EC2 Instance ID, instance type, and steps to reproduce."""


def vllm_inference_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a hardened Ubuntu 24.04 LTS GPU inference AMI built by CoreNova Intelligence Limited. It launches a private, OpenAI-compatible vLLM endpoint inside your AWS VPC with auto-generated Bearer API key authentication, optional persistent EBS model cache, and configurable idle GPU auto-stop.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or multi-GPU instances.
2. Note: New AWS accounts have a default GPU (G/P) vCPU quota of 0; request a quota increase in Service Quotas if launch fails with VcpuLimitExceeded.
3. Optional: attach a secondary EBS volume for persistent model cache (auto-mounted at /var/lib/vllm/models on first boot).
4. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.

**Quick start**

sudo corenova-vllm-ctl status
sudo corenova-vllm-ctl show-key
sudo corenova-vllm-ctl set-model Qwen/Qwen2.5-7B-Instruct
sudo corenova-vllm-ctl set-idle-stop 30

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""


def whisper_stt_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a private, OpenAI-compatible Speech-to-Text API AMI powered by faster-whisper on Ubuntu 24.04 LTS. All audio stays inside your AWS VPC with zero external egress. Automatically accelerates with NVIDIA CUDA (float16) on GPU instances and falls back to int8 on CPU instances.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or CPU instances (t3.xlarge / m6i.xlarge).
2. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.
3. Retrieve the auto-generated Bearer API key and verify /health.

**Quick start**

sudo corenova-whisper-ctl status
sudo corenova-whisper-ctl show-key
sudo corenova-whisper-ctl set-model large-v3-turbo
sudo corenova-whisper-ctl set-idle-stop 30

Optional S3 batch mode: set S3_INPUT_BUCKET and S3_OUTPUT_BUCKET in /etc/corenova/whisper.env and attach an IAM role with S3 read/write permissions.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""


def ai_inference_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} - security-hardened AI inference AMI for Ubuntu 22.04 LTS (x86_64) built by CoreNova Intelligence Limited. Open WebUI and Ollama start automatically on first boot via Docker Compose behind an nginx TLS endpoint; an optional vLLM profile is included.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace, then launch in us-east-1.
2. Instance type: {product["recommended_instance_type"]}, g5.xlarge, g4dn.xlarge, or another NVIDIA GPU instance type.
3. Key pair: select your EC2 SSH key. Password login is disabled.
4. Security group: allow inbound TCP 22 (admin) and TCP 443 (Open WebUI) from trusted ranges only.
5. Optional: attach an extra EBS volume for model storage; it is mounted at /mnt/models on first boot.
6. Optional: attach an IAM instance profile with CloudWatch Logs permissions to enable the preinstalled CloudWatch Agent.

**First connection**

ssh -i your-key.pem {product["ssh_username"]}@YOUR_PUBLIC_IP

**First login to Open WebUI**

Browse to https://YOUR_PUBLIC_IP (self-signed certificate; replace the files under /opt/corenova/ai/certs with your own).
User: admin@local.host
Password: your EC2 Instance ID.

**Post-launch verification**

nvidia-smi
systemctl is-active auditd chrony rsyslog
sudo systemctl is-active ufw
sudo systemctl is-active docker
sudo docker ps
Expected: containers corenova-ollama and corenova-open-webui running (images download on first boot).

**Sensitive data and credentials**

The AMI does not include hardcoded passwords, private keys, AWS credentials, or model artifacts. The Open WebUI admin password is derived from the buyer's own EC2 Instance ID at first boot. AI engine ports (8080, 11434, 8000) are bound to localhost and denied by UFW; only the nginx HTTPS endpoint is reachable.

**Encryption**

The Marketplace source AMI uses unencrypted EBS snapshots as required for AWS Marketplace AMI ingestion. Buyers can launch or copy the AMI with encrypted EBS volumes according to their own AWS account policy.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/

Include AWS Region, AMI ID, EC2 Instance ID, instance type, and steps to reproduce."""


def vllm_inference_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a hardened Ubuntu 24.04 LTS GPU inference AMI built by CoreNova Intelligence Limited. It launches a private, OpenAI-compatible vLLM endpoint inside your AWS VPC with auto-generated Bearer API key authentication, optional persistent EBS model cache, and configurable idle GPU auto-stop.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or multi-GPU instances.
2. Note: New AWS accounts have a default GPU (G/P) vCPU quota of 0; request a quota increase in Service Quotas if launch fails with VcpuLimitExceeded.
3. Optional: attach a secondary EBS volume for persistent model cache (auto-mounted at /var/lib/vllm/models on first boot).
4. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.

**Quick start**

sudo corenova-vllm-ctl status
sudo corenova-vllm-ctl show-key
sudo corenova-vllm-ctl set-model Qwen/Qwen2.5-7B-Instruct
sudo corenova-vllm-ctl set-idle-stop 30

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""


def whisper_stt_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a private, OpenAI-compatible Speech-to-Text API AMI powered by faster-whisper on Ubuntu 24.04 LTS. All audio stays inside your AWS VPC with zero external egress. Automatically accelerates with NVIDIA CUDA (float16) on GPU instances and falls back to int8 on CPU instances.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.xlarge, g6e.xlarge, g5.xlarge, g4dn.xlarge, or CPU instances (t3.xlarge / m6i.xlarge).
2. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.
3. Retrieve the auto-generated Bearer API key and verify /health.

**Quick start**

sudo corenova-whisper-ctl status
sudo corenova-whisper-ctl show-key
sudo corenova-whisper-ctl set-model large-v3-turbo
sudo corenova-whisper-ctl set-idle-stop 30

Optional S3 batch mode: set S3_INPUT_BUCKET and S3_OUTPUT_BUCKET in /etc/corenova/whisper.env and attach an IAM role with S3 read/write permissions.

**Support**

Email: support@corenovacloud.com
Web: https://www.corenovacloud.com/"""



def strata_inference_usage(product: dict[str, Any], ami_id: str) -> str:
    return f"""**Overview**

{product["title"]} is a hardened Ubuntu 24.04 LTS single-GPU MoE inference AMI built by CoreNova Intelligence Limited. It runs the MIT-licensed Strata Inference Engine inside your AWS VPC with OpenAI-compatible (/v1/chat/completions) and Anthropic-compatible (/v1/messages) APIs, automatic EC2 NVMe storage mounting, auto-generated API key authentication, optional S3 private model sync, and configurable idle GPU auto-stop.

Recommended instance type: {product["recommended_instance_type"]}.
AMI: {ami_id} (us-east-1).

**Launch checklist**

1. Subscribe in AWS Marketplace (7-day free trial included), then launch on g6.4xlarge, g5.4xlarge, g6e.2xlarge, or other supported g4dn/g5/g6/g6e instances.
2. Note: New AWS accounts have a default GPU (G/P) vCPU quota of 0; request a quota increase in Service Quotas if launch fails with VcpuLimitExceeded.
3. EC2 local NVMe Instance Store (or an attached secondary EBS volume) is automatically formatted and mounted at /var/lib/strata on first boot for fast model and n-gram table storage.
4. Connect via AWS Systems Manager Session Manager (recommended) or SSH key-only fallback.

**Quick start**

sudo corenova-strata-ctl status
sudo corenova-strata-ctl show-key
sudo corenova-strata-ctl connect
sudo corenova-strata-ctl set-model inkling-2-mini SQ-20
sudo corenova-strata-ctl set-idle-stop 30

Optional VPC-only S3 model loading: sudo corenova-strata-ctl set-s3-model s3://your-bucket/models/
Optional automatic HTTPS: sudo corenova-strata-ctl enable-tls llm.yourdomain.com

**Support**

Email: support@corenovacloud.com
Web: https://docs.corenovacloud.com/strata-inference-ami/"""
