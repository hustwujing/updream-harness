#!/bin/bash
set -euo pipefail

if [[ $# -ne 1 || ( "$1" != --check && ! "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$ ) ]]; then
  echo 'usage: init-artifact.sh PROJECT_NAME | --check' >&2
  exit 2
fi
project="$1"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
skill_root="$(cd "$script_dir/.." && pwd)"
if [[ "$project" != --check && ( -e "$project" || -L "$project" ) ]]; then
  echo 'project_already_exists' >&2
  exit 2
fi
if ! command -v node >/dev/null || ! global_root="$(npm root -g 2>/dev/null)" || [[ ! -d "$global_root" ]]; then
  echo 'offline dependency unavailable: offline_dependency_unavailable (Node toolchain)' >&2
  exit 3
fi

# Check the entire template before creating files. Only report package names.
node - "$skill_root/template" "$global_root" <<'NODE'
const fs=require('fs'), path=require('path');
const pkg=JSON.parse(fs.readFileSync(path.join(process.argv[2],'package.json'),'utf8'));
const missing=Object.keys({...pkg.dependencies,...pkg.devDependencies})
  .filter(name=>!fs.existsSync(path.join(process.argv[3],name,'package.json'))).sort();
if(missing.length) {
  console.error('offline dependency unavailable: offline_dependency_unavailable ('+missing.length+') '+missing.slice(0,3).join(', '));
  process.exit(3);
}
NODE
if [[ "$project" == --check ]]; then
  echo 'offline_dependencies_ready'
  exit 0
fi
mkdir "$project"
cp -R "$skill_root/template/." "$project/"
chmod -R u+rwX "$project"
tar -xzf "$script_dir/shadcn-components.tar.gz" -C "$project/src"

node - "$project" "$global_root" <<'NODE'
const fs=require('fs'), path=require('path');
const project=path.resolve(process.argv[2]);
const pkg=JSON.parse(fs.readFileSync(path.join(project,'package.json'),'utf8'));
for(const name of Object.keys({...pkg.dependencies,...pkg.devDependencies})){
  const target=path.join(project,'node_modules',name);
  fs.mkdirSync(path.dirname(target),{recursive:true});
  fs.symlinkSync(path.join(process.argv[3],name),target,'dir');
}
NODE
echo "offline web artifact initialized: $project"
