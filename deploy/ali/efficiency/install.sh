#!/usr/bin/env bash
# Run from Ali checkout root. Package only the reviewed, committed report code.
set -euo pipefail
[[ $EUID == 0 && $(pwd -P) == "$(realpath /data/wujing02/sandbox-harness-platform-parallel-ali)" ]]
[[ -d .data && ! -L .data && $(stat -c %u:%a .data) == 0:755 ]]
umask 022
revision=$(git rev-parse HEAD)
target=".data/efficiency-$revision"
link=.data/efficiency-current
[[ ! -e $link || -L $link ]]
stage=$(mktemp -d .data/efficiency-stage.XXXXXXXX)
git archive "$revision" tools/{efficiency_watch,agent_efficiency_report,model_usage_report,sandbox_health,application_health}.py \
  src/sandbox_harness/common deploy/ali/efficiency | tar -x -C "$stage"
chmod 755 "$stage"
chmod -R go-w "$stage"
if [[ -e $target ]]; then
  [[ -d $target && ! -L $target && $(stat -c %u:%a "$target") == 0:755 ]]
  diff -qr "$stage" "$target"
else
  mv -T "$stage" "$target"
fi
for unit in "$target"/deploy/ali/efficiency/*.{service,timer}; do
  install -o root -g root -m 644 "$unit" /etc/systemd/system/
done
ln -s "efficiency-$revision" "$link.new.$$"
mv -Tf "$link.new.$$" "$link"
systemctl daemon-reload
base=sandbox-harness-parallel-ali-efficiency
for n in 0 1; do
  systemctl start "$base@$n.service"
  systemctl enable --now "$base@$n.timer"
  systemctl is-active "$base@$n.timer"
done
health=sandbox-harness-parallel-ali-sandbox-health
systemctl start "$health.service"
systemctl enable --now "$health.timer"
systemctl is-active "$health.timer"
application=sandbox-harness-parallel-ali-application-health
systemctl start "$application.service"
systemctl enable --now "$application.timer"
systemctl is-active "$application.timer"
