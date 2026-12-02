#!/usr/bin/env bash
# Moves the retired hosts from GitHub Pages to the retire-hosts CloudFront distribution, or back.
# Each host changes in one atomic Route53 batch, so it never stops resolving.
#
#   ./swap-dns.sh <hosted-zone-id>             show the change to CloudFront, apply nothing
#   ./swap-dns.sh <hosted-zone-id> --apply     apply it
#   ./swap-dns.sh <hosted-zone-id> --revert    show the change back to GitHub Pages
#   ./swap-dns.sh <hosted-zone-id> --revert --apply
set -euo pipefail

zone="${1:?hosted zone id of idfkit.com}"
shift
revert=no apply=no
for arg in "$@"; do
  case "$arg" in
    --revert) revert=yes ;;
    --apply) apply=yes ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done
hosts=(py.idfkit.com js.idfkit.com)
pages=idfkit.github.io
cloudfront_zone=Z2FDTNDATAQYW2 # fixed hosted zone id of every CloudFront distribution

target="$(aws cloudformation describe-stacks --region us-east-1 --stack-name retire-hosts \
  --query "Stacks[0].Outputs[?OutputKey=='DistributionDomain'].OutputValue" --output text)"
echo "distribution: $target"

for host in "${hosts[@]}"; do
  current="$(aws route53 list-resource-record-sets --hosted-zone-id "$zone" \
    --query "ResourceRecordSets[?Name=='$host.' && (Type=='CNAME' || Type=='A' || Type=='AAAA')]" --output json)"
  batch="$(python3 - "$current" "$host" "$target" "$cloudfront_zone" "$pages" "$revert" <<'PY'
import json, sys
current, host, target, cf_zone, pages, revert = json.loads(sys.argv[1]), *sys.argv[2:]
types = {r["Type"] for r in current}
alias = {"HostedZoneId": cf_zone, "DNSName": target, "EvaluateTargetHealth": False}
if revert == "yes":
    if types != {"A", "AAAA"}:
        sys.exit(f"{host}: expected A and AAAA aliases to revert, found {sorted(types)}")
    create = [{"Name": host, "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": pages}]}]
else:
    if types != {"CNAME"}:
        sys.exit(f"{host}: expected one CNAME to replace, found {sorted(types) or 'nothing'}")
    create = [{"Name": host, "Type": t, "AliasTarget": alias} for t in ("A", "AAAA")]
changes = [{"Action": "DELETE", "ResourceRecordSet": r} for r in current]
changes += [{"Action": "CREATE", "ResourceRecordSet": r} for r in create]
print(json.dumps({"Comment": f"{'restore' if revert == 'yes' else 'retire'} {host} (FR-031)", "Changes": changes}, indent=2))
PY
)"
  echo "$batch"
  if [ "$apply" = yes ]; then
    aws route53 change-resource-record-sets --hosted-zone-id "$zone" --change-batch "$batch" \
      --query ChangeInfo.Status --output text
  fi
done
[ "$apply" = yes ] || echo "nothing applied; rerun with --apply"
