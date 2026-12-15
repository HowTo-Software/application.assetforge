#!/usr/bin/env bash
# Retires a login that AssetForge used to run under: moves its home folders to another user and removes it.
#   sudo bash scripts/ops/retire_user.sh plan|apply [old-user] [new-user]      defaults: afforge -> htsadmin
# plan only prints. apply: moves every top-level folder of /home/<old> to /home/<new> (stops if a name already exists), re-owns
# only files the old user owned (container-owned files keep their owner), rewrites /home/<old> in small text files, recreates
# stand-alone containers that bind-mount the old home (the old container is kept stopped as <name>-before-<new>), keeps the old
# user's SSH keys and Docker credentials for <new>, removes its sudoers file, deletes the user and archives what is left in
# /root/<old>-migration. If /tmp/af_key exists, its content is written as ASSETFORGE_LLM_GATEWAY_KEY (and $AF_GATEWAY_URL as the
# URL) into the .env of the running assetforge-api-1 container, and the file is shredded.
set -euo pipefail
MODE=${1:-plan}; U=${2:-afforge}; N=${3:-htsadmin}; OLD=/home/$U; NEW=/home/$N
LOG=/root/$U-migration; mkdir -p -m 700 "$LOG"
act() { if [ "$MODE" = apply ]; then echo "+ $*"; "$@"; else echo "  would: $*"; fi; }
say() { echo "== $*"; }
say "$(hostname): $MODE"
if ! id "$U" >/dev/null 2>&1; then echo "no $U user here; nothing to do"; [ -f /tmp/af_key ] && shred -u /tmp/af_key; exit 0; fi
id "$N" >/dev/null

# 1. what moves
items=(); for p in "$OLD"/*; do [ -e "$p" ] && items+=("${p##*/}"); done
say "top-level items in $OLD -> $NEW: ${items[*]:-none}"
for b in "${items[@]}"; do [ -e "$NEW/$b" ] && { echo "!! $NEW/$b already exists; stopping before any change"; exit 1; }; done
sched=$( { crontab -l -u "$U" 2>/dev/null | grep -vE '^\s*(#|$)' | sed "s/^/crontab: /"
           ls "$OLD/.config/systemd/user" 2>/dev/null | sed "s/^/user unit: /"
           grep -lE "^\s*User=$U\s*$" /etc/systemd/system/*.service /lib/systemd/system/*.service 2>/dev/null | sed "s/^/system unit: /"; } || true)
if [ -n "$sched" ]; then echo "!! $U still has scheduled work (move it to $N first):"; echo "$sched" | sed 's/^/  /'; [ "$MODE" = apply ] && exit 1; fi
if pgrep -u "$U" >/dev/null; then echo "!! $U still has processes:"; ps -u "$U" -o pid,cmd --no-headers; [ "$MODE" = apply ] && exit 1; fi

# 2. containers that bind-mount the old home
recreate=()
for c in $(docker ps -aq); do
  name=$(docker inspect -f '{{.Name}}' "$c"); name=${name#/}
  docker inspect -f '{{range .Mounts}}{{if eq .Type "bind"}}{{.Source}} {{end}}{{end}}' "$c" | grep -q "$OLD/" || continue
  if [ "$(docker inspect -f '{{.State.Running}}' "$c")" = true ] || [ "$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$c")" != no ] && [ -z "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c")" ]; then
    recreate+=("$name")
  else
    echo "  $name: exited/compose container with old paths; left as is (stays stopped; still points at the old paths)"
  fi
done
say "containers to recreate with new paths: ${recreate[*]:-none}"
for name in "${recreate[@]}"; do
  docker inspect "$name" > "$LOG/$name.inspect.json"
  python3 - "$LOG/$name.inspect.json" "$OLD" "$NEW" "$LOG/$name.env" > "$LOG/$name.run" <<'PY'
import json, sys, subprocess, shlex
c = json.load(open(sys.argv[1]))[0]; old, new, envf = sys.argv[2:5]
hc, cfg = c["HostConfig"], c["Config"]
img = json.loads(subprocess.check_output(["docker", "image", "inspect", cfg["Image"]]))[0]["Config"]
a = ["docker", "run", "-d", "--name", c["Name"].lstrip("/")]
rp = hc.get("RestartPolicy") or {}
if rp.get("Name") and rp["Name"] != "no": a += ["--restart", rp["Name"] + (f":{rp['MaximumRetryCount']}" if rp["Name"] == "on-failure" and rp.get("MaximumRetryCount") else "")]
if hc.get("Init"): a.append("--init")
for d in hc.get("DeviceRequests") or []:
    if d.get("Count") == -1: a += ["--gpus", "all"]
    elif d.get("DeviceIDs"): a += ["--gpus", "device=" + ",".join(d["DeviceIDs"])]
    else: a += ["--gpus", str(d.get("Count"))]
if hc.get("IpcMode") not in (None, "", "private", "shareable"): a += ["--ipc", hc["IpcMode"]]
if hc.get("NetworkMode") not in (None, "", "default", "bridge"): a += ["--network", hc["NetworkMode"]]
if hc.get("PidMode"): a += ["--pid", hc["PidMode"]]
if hc.get("Privileged"): a.append("--privileged")
for u in hc.get("Ulimits") or []: a += ["--ulimit", f"{u['Name']}={u['Soft']}" + (f":{u['Hard']}" if u['Hard'] != u['Soft'] else "")]
for x in hc.get("CapDrop") or []: a += ["--cap-drop", x]
for x in hc.get("CapAdd") or []: a += ["--cap-add", x]
for x in hc.get("SecurityOpt") or []: a += ["--security-opt", x]
for x in hc.get("GroupAdd") or []: a += ["--group-add", x]
for d in hc.get("Devices") or []: a += ["--device", f"{d['PathOnHost']}:{d['PathInContainer']}:{d['CgroupPermissions']}"]
if hc.get("ShmSize") and hc["ShmSize"] != 67108864: a += ["--shm-size", str(hc["ShmSize"])]
if hc.get("NanoCpus"): a += ["--cpus", str(hc["NanoCpus"] / 1e9)]
if hc.get("Memory"): a += ["--memory", str(hc["Memory"])]
for k, v in (hc.get("Tmpfs") or {}).items(): a += ["--tmpfs", f"{k}:{v}" if v else k]
for k, v in (hc.get("PortBindings") or {}).items():
    for b in v or []: a += ["-p", (f"{b['HostIp']}:" if b.get("HostIp") else "") + f"{b.get('HostPort','')}:{k}"]
for h in hc.get("ExtraHosts") or []: a += ["--add-host", h]
if cfg.get("User") and cfg["User"] != (img.get("User") or ""): a += ["--user", cfg["User"]]
if cfg.get("WorkingDir") and cfg["WorkingDir"] != (img.get("WorkingDir") or ""): a += ["--workdir", cfg["WorkingDir"]]
for m in c["Mounts"]:
    ro = "" if m.get("RW", True) else ":ro"
    if m["Type"] == "volume": a += ["-v", f"{m['Name']}:{m['Destination']}{ro}"]
    elif m["Type"] == "bind":
        src = new + m["Source"][len(old):] if m["Source"] == old or m["Source"].startswith(old + "/") else m["Source"]
        a += ["-v", f"{src}:{m['Destination']}{ro}"]
    elif m["Type"] != "tmpfs": sys.exit(f"unsupported mount type {m['Type']}")
img_env = set(img.get("Env") or [])
with open(envf, "w") as f:
    for e in cfg.get("Env") or []:
        if e not in img_env:
            if "\n" in e: sys.exit("multi-line env value; recreate by hand")
            f.write(e + "\n")
a += ["--env-file", envf]
ep, cmd = cfg.get("Entrypoint"), cfg.get("Cmd")
if ep != img.get("Entrypoint"):
    if not ep or len(ep) != 1: sys.exit("custom multi-part entrypoint; recreate by hand")
    a += ["--entrypoint", ep[0]]
a.append(cfg["Image"])
if cmd != img.get("Cmd") or ep != img.get("Entrypoint"): a += cmd or []
print(" ".join(shlex.quote(x) for x in a))
PY
  chmod 600 "$LOG/$name.env"
  echo "  $name -> $(sed "s#--env-file [^ ]*#--env-file <saved env>#" "$LOG/$name.run")"
done

# 3. text config files that mention the old home (rewritten after the move)
mapfile -t texts < <(for b in "${items[@]}"; do find "$OLD/$b" \( -name .git -o -name node_modules -o -name __pycache__ \) -prune -o -type f -size -2048k -print0 2>/dev/null | xargs -0 -r grep -lI -- "$OLD" 2>/dev/null || true; done)
say "files that mention $OLD (${#texts[@]}): $(printf '%s ' "${texts[@]:0:25}")"

# 4. ssh, docker credentials, sudoers, other files
say "ssh: authorized keys to keep for $N:"; awk 'NF{print "  " $NF}' "$OLD/.ssh/authorized_keys" 2>/dev/null || true
for k in "$OLD"/.ssh/*; do b=${k##*/}; case $b in authorized_keys|known_hosts*|\*) continue;; esac; echo "  key file $b$([ -e "$NEW/.ssh/$b" ] && echo ' ($N already has one with this name: kept as '"$b.$U"')')"; done
[ -f "$OLD/.docker/config.json" ] && say "docker credentials of $U: merged into $N's"
ls /etc/sudoers.d/*$U* 2>/dev/null | sed 's/^/== sudoers file to remove: /' || true
vols=$(ls -d /var/lib/docker/volumes/*/_data 2>/dev/null | while read -r d; do [ -n "$(find "$d" -maxdepth 2 -user "$U" -print -quit 2>/dev/null)" ] && echo "$d"; done || true)
say "docker volumes with $U-owned files (re-owned to $N): ${vols:-none}"
envf=""; [ -n "$(docker ps -q -f name=^assetforge-api-1$)" ] && envf=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.environment_file"}}' assetforge-api-1 | cut -d, -f1)
[ -n "$envf" ] && say "AssetForge .env: $envf -> ${envf/#$OLD/$NEW} (gateway URL/key set if /tmp/af_key is present)"

[ "$MODE" = apply ] || { say "plan only; nothing changed"; exit 0; }

# ---------------------------------------------------------------- apply
tar czf "$LOG/rewritten-originals.tgz" -C / "${texts[@]#/}" 2>/dev/null || true
for b in "${items[@]}"; do
  act mv "$OLD/$b" "$NEW/$b"
  act chown -R --from="$U" "$N" "$NEW/$b"; act chown -R --from=":$U" ":$N" "$NEW/$b"
done
for f in "${texts[@]}"; do nf="$NEW${f#$OLD}"; sed -i "s#$OLD#$NEW#g" "$nf" && echo "  rewrote $nf"; done
for d in $vols; do act chown -R --from="$U" "$N" "$d"; act chown -R --from=":$U" ":$N" "$d"; done

install -d -m 700 -o "$N" -g "$N" "$NEW/.ssh"
touch "$NEW/.ssh/authorized_keys" "$NEW/.ssh/known_hosts"; chown "$N:$N" "$NEW/.ssh/authorized_keys" "$NEW/.ssh/known_hosts"; chmod 600 "$NEW/.ssh/authorized_keys"
for f in authorized_keys known_hosts; do
  [ -f "$OLD/.ssh/$f" ] || continue
  while IFS= read -r l; do [ -n "$l" ] && ! grep -qxF -- "$l" "$NEW/.ssh/$f" && echo "$l" >> "$NEW/.ssh/$f"; done < "$OLD/.ssh/$f"
done
for k in "$OLD"/.ssh/*; do b=${k##*/}; case $b in authorized_keys|known_hosts*|\*) continue;; esac
  t="$NEW/.ssh/$b"; [ -e "$t" ] && t="$t.$U"; cp -p "$k" "$t"; chown "$N:$N" "$t"; chmod go-rwx "$t"; echo "  ssh key file -> $t"; done
if [ -f "$OLD/.docker/config.json" ]; then
  install -d -o "$N" -g "$N" "$NEW/.docker"
  python3 - "$OLD/.docker/config.json" "$NEW/.docker/config.json" <<'PY'
import json, os, sys
src, dst = sys.argv[1:3]
a = json.load(open(src)); b = json.load(open(dst)) if os.path.exists(dst) else {}
for k, v in a.items():
    if isinstance(v, dict): b[k] = {**v, **b.get(k, {})}
    else: b.setdefault(k, v)
json.dump(b, open(dst, "w"), indent=2); print("  docker credentials merged into", dst)
PY
  chown "$N:$N" "$NEW/.docker/config.json"; chmod 600 "$NEW/.docker/config.json"
fi

failed=()
for name in "${recreate[@]}"; do
  act docker stop "$name"; act docker rename "$name" "$name-before-$N"
  if bash "$LOG/$name.run" && sleep 15 && [ "$(docker inspect -f '{{.State.Running}} {{.State.Restarting}} {{.RestartCount}}' "$name")" = 'true false 0' ]; then
    docker update --restart no "$name-before-$N" >/dev/null; echo "  $name recreated (old one kept stopped as $name-before-$N)"
  else
    echo "!! $name failed to start with the new paths"; docker logs --tail 20 "$name" 2>&1 || true
    docker rm -f "$name" 2>/dev/null || true; docker rename "$name-before-$N" "$name"; failed+=("$name")
  fi
done
if [ "${#failed[@]}" -gt 0 ]; then  # put everything back as it was, then restart the old containers; the user is kept
  echo "!! rolling back: moving the folders back to $OLD"
  for b in "${items[@]}"; do mv "$NEW/$b" "$OLD/$b"; chown -R --from="$N" "$U" "$OLD/$b"; chown -R --from=":$N" ":$U" "$OLD/$b"; done
  [ "${#texts[@]}" -gt 0 ] && tar xzf "$LOG/rewritten-originals.tgz" -C /
  for name in "${failed[@]}"; do docker start "$name"; done
  [ -f /tmp/af_key ] && shred -u /tmp/af_key
  echo "!! nothing else was changed except: ssh keys/docker credentials copied to $N; $U is NOT removed"; exit 1
fi

if [ -n "$envf" ]; then
  nf=${envf/#$OLD/$NEW}
  if [ -f /tmp/af_key ] && [ -f "$nf" ]; then
    k=$(cat /tmp/af_key); cp -p "$nf" "$nf.bak-litellm"
    for kv in "ASSETFORGE_LLM_GATEWAY_URL=${AF_GATEWAY_URL:?set AF_GATEWAY_URL}" "ASSETFORGE_LLM_GATEWAY_KEY=$k"; do
      grep -v "^${kv%%=*}=" "$nf" > "$nf.tmp" || true; printf '%s\n' "$kv" >> "$nf.tmp"; cat "$nf.tmp" > "$nf"; rm -f "$nf.tmp"
    done; echo "  gateway URL/key written to $nf"
  fi
fi
[ -f /tmp/af_key ] && shred -u /tmp/af_key

for f in /etc/sudoers.d/*$U*; do [ -e "$f" ] && act rm -f "$f"; done
visudo -c >/dev/null && echo "  sudoers ok"
loginctl terminate-user "$U" 2>/dev/null || true
act userdel "$U"
getent group "$U" >/dev/null && act groupdel "$U" || true
tar czf "$LOG/$U-home-leftovers.tgz" -C /home "$U" && act rm -rf "$OLD"
rm -f "/var/mail/$U" "/var/spool/mail/$U"
chmod 600 "$LOG"/*.tgz 2>/dev/null || true
say "done: $U removed; logs/backups in $LOG"
docker ps --format '{{.Names}}: {{.Status}}' | grep -E 'assetforge|vlm' || true
