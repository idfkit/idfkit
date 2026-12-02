#!/usr/bin/env bash
# Moves the retired hosts between GitHub Pages and the retire-hosts CloudFront distribution.
# Each host changes in one atomic Route53 batch, so it never stops resolving.
#
#   ./swap-dns.sh <zone-id> --pin-pages [--apply]   CNAME -> GitHub Pages A/AAAA (before the stack)
#   ./swap-dns.sh <zone-id> [--apply]               -> A/AAAA aliases to CloudFront
#   ./swap-dns.sh <zone-id> --revert [--apply]      -> CNAME to idfkit.github.io, as before
#
# Without --apply nothing changes; the batch is printed.
#
# WHY --pin-pages EXISTS. A CA checking CAA for a host that is a CNAME follows the CNAME, and
# idfkit.github.io's CAA records allow only GitHub's CAs, so ACM cannot issue the stack's
# certificate while the hosts are CNAMEs (validation FAILED). GitHub Pages serves the same custom
# domains on its fixed addresses, so pinning them keeps the sites up while CAA falls back to
# idfkit.com's records, which allow Amazon.
set -euo pipefail

zone="${1:?hosted zone id of idfkit.com}"
shift
mode=cloudfront apply=no
for arg in "$@"; do
  case "$arg" in
    --pin-pages) mode=pages ;;
    --revert) mode=cname ;;
    --apply) apply=yes ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done
hosts=(py.idfkit.com js.idfkit.com)

target=""
if [ "$mode" = cloudfront ]; then
  target="$(aws cloudformation describe-stacks --region us-east-1 --stack-name retire-hosts \
    --query "Stacks[0].Outputs[?OutputKey=='DistributionDomain'].OutputValue" --output text)"
  case "$target" in
    *.cloudfront.net) echo "distribution: $target" ;;
    *) echo "the retire-hosts stack has no distribution output (got '$target'); deploy it first" >&2; exit 1 ;;
  esac
fi

for host in "${hosts[@]}"; do
  current="$(aws route53 list-resource-record-sets --hosted-zone-id "$zone" \
    --query "ResourceRecordSets[?Name=='$host.' && (Type=='CNAME' || Type=='A' || Type=='AAAA')]" --output json)"
  batch="$(python3 - "$current" "$host" "$mode" "$target" <<'PY'
import json, sys

current, host, mode, target = json.loads(sys.argv[1]), *sys.argv[2:]
PAGES_A = ["185.199.108.153", "185.199.109.153", "185.199.110.153", "185.199.111.153"]
PAGES_AAAA = ["2606:50c0:8000::153", "2606:50c0:8001::153", "2606:50c0:8002::153", "2606:50c0:8003::153"]
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"  # fixed hosted zone id of every CloudFront distribution


def plain(kind: str, values: list[str]) -> dict:
    return {"Name": host, "Type": kind, "TTL": 300, "ResourceRecords": [{"Value": v} for v in values]}


if mode == "pages":
    want = [plain("A", PAGES_A), plain("AAAA", PAGES_AAAA)]
elif mode == "cloudfront":
    alias = {"HostedZoneId": CLOUDFRONT_ZONE, "DNSName": target, "EvaluateTargetHealth": False}
    want = [{"Name": host, "Type": kind, "AliasTarget": alias} for kind in ("A", "AAAA")]
else:
    want = [plain("CNAME", ["idfkit.github.io"])]

types = sorted(r["Type"] for r in current)
if types not in (["CNAME"], ["A", "AAAA"]):
    sys.exit(f"{host}: expected a CNAME or an A and AAAA pair, found {types or 'nothing'}; refusing to guess")
print(json.dumps({
    "Comment": f"{host} -> {mode} (FR-031)",
    "Changes": [{"Action": "DELETE", "ResourceRecordSet": r} for r in current]
    + [{"Action": "CREATE", "ResourceRecordSet": r} for r in want],
}, indent=2))
PY
)"
  echo "$batch"
  if [ "$apply" = yes ]; then
    aws route53 change-resource-record-sets --hosted-zone-id "$zone" --change-batch "$batch" \
      --query ChangeInfo.Status --output text
  fi
done
[ "$apply" = yes ] || echo "nothing applied; rerun with --apply"
