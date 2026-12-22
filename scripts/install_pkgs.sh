#!/bin/bash
# クラウドセッション（Claude Code on the web）の開始時に、プロジェクト固有の依存を導入する。
#
# - CI と同じ Python 3.11 で .venv を作り、requirements.txt・pytest・ruff（CI と同じ版）を入れる。
#   クラウドの標準 python3 は 3.13 のことがあり、requirements.txt がピンする numpy 1.26 には
#   3.13 用のホイールがないため、標準 python3 に直接 pip install すると失敗または長時間のビルドになる
# - requirements.txt のハッシュが前回の導入時と同じなら何もしない（resume のたびに再導入しない）
# - pip の出力はログファイルに逃がし、標準出力には要約 1 行だけを出す（SessionStart hook の
#   標準出力はセッションのコンテキストに入るため）
# - 失敗してもセッションの開始は止めない（終了コード 0）。原因はログの末尾を標準エラーに出す
# - ローカル（Windows + Conda）では CLAUDE_CODE_REMOTE が "true" でないため即座に終了する

if [ "$CLAUDE_CODE_REMOTE" != "true" ]; then
  exit 0
fi

project_dir="${CLAUDE_PROJECT_DIR:-$(pwd)}"
cd "$project_dir" || exit 0

venv_dir="$project_dir/.venv"
stamp="$venv_dir/.requirements.sha256"
log="$venv_dir/install.log"
# ruff の版は CI の設定を正本として読む（読めないときは版を指定しない）
ruff_version="$(sed -n 's/.*pip install ruff==\([0-9][0-9A-Za-z.]*\).*/\1/p' .github/workflows/ci.yml | head -n 1)"
ruff_spec="ruff${ruff_version:+==$ruff_version}"

# .venv の bin を以降の Bash 呼び出しの PATH に載せる（CLAUDE_ENV_FILE は SessionStart hook にだけ渡される）
export_env() {
  if [ -n "${CLAUDE_ENV_FILE:-}" ]; then
    {
      echo "export VIRTUAL_ENV=\"$venv_dir\""
      echo "export PATH=\"$venv_dir/bin:\$PATH\""
    } >> "$CLAUDE_ENV_FILE"
  fi
}

# CI に合わせて 3.11 を優先し、なければ標準の python3 を使う
# （uv がある場合は、3.11 が入っていなくても uv に取得させる）
if command -v python3.11 >/dev/null 2>&1; then
  base_python="python3.11"
else
  base_python="python3"
fi

want_hash="$(sha256sum requirements.txt | cut -d' ' -f1)-ruff${ruff_version}"
if [ -x "$venv_dir/bin/python" ] && [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$want_hash" ]; then
  export_env
  echo "install_pkgs: 依存は導入済み（.venv、$("$venv_dir/bin/python" --version 2>&1)）"
  exit 0
fi

mkdir -p "$venv_dir"
: > "$log"

install_ok=true
if command -v uv >/dev/null 2>&1; then
  {
    { uv venv --allow-existing --python 3.11 "$venv_dir" ||
      uv venv --allow-existing --python "$base_python" "$venv_dir"; } &&
      VIRTUAL_ENV="$venv_dir" uv pip install -r requirements.txt pytest "$ruff_spec"
  } >> "$log" 2>&1 || install_ok=false
else
  {
    "$base_python" -m venv "$venv_dir" &&
      "$venv_dir/bin/python" -m pip install --no-input -q -r requirements.txt pytest \
        "$ruff_spec"
  } >> "$log" 2>&1 || install_ok=false
fi

if [ "$install_ok" != true ]; then
  echo "install_pkgs: 依存の導入に失敗しました（ログ: $log）" >&2
  tail -n 20 "$log" >&2
  exit 0
fi

# cryptography（earthengine-api -> google-auth 経由の依存）が cffi と衝突して
# ModuleNotFoundError: _cffi_backend になる事例があったため、import できない場合だけ入れ直す
if ! "$venv_dir/bin/python" -c "import cryptography.hazmat.bindings._rust" >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    VIRTUAL_ENV="$venv_dir" uv pip install --reinstall cffi cryptography >> "$log" 2>&1 || true
  else
    "$venv_dir/bin/python" -m pip install --no-input -q --force-reinstall cffi cryptography \
      >> "$log" 2>&1 || true
  fi
fi

echo "$want_hash" > "$stamp"
export_env
echo "install_pkgs: 依存を導入しました（.venv、$("$venv_dir/bin/python" --version 2>&1)、ログ: .venv/install.log）"
exit 0
