#!/usr/bin/env bash
# 麻雀コーチのスマホ版で使う Mikiri（Miai の推論エンジン）を WebAssembly にする。
# Mikiri の bindings/web/build_wasm.sh を元に、emcc の代わりに em++ でリンクし、出力先を mobile/web/mikiri/ にした物。
# 行列の掛け算（linear_f32）だけは、速くした mobile/mikiri/linear_wasm_rows.cpp を使う（gemm.cpp の元の物は
# -DMIKIRI_GEMM で名前を変えて使わない）。答えは元の物とビット単位で同じ。確かめ方: 元の Mikiri の
# bindings/web/build_wasm.sh で作った物と、この物に同じ牌譜を全員の席で流し、答えの文字列がすべて同じになること。
#   git clone --branch v2612 https://github.com/nanomena/mikiri vendor/mikiri-src
#   bash mobile/mikiri/build.sh            （Emscripten の em++ が PATH にあること）
# (original note) Builds mikiri.wasm (WASM SIMD128) via Emscripten.
# Default: single-threaded (works everywhere including Chrome extensions without COOP/COEP).
# Optional: pass --pthreads to enable SharedArrayBuffer thread pool for web apps.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ="$(cd "${HERE}/../.." && pwd)"
MIKIRI_ROOT="${MIKIRI_SRC:-${PROJ}/vendor/mikiri-src}"
SCRIPT_DIR="${MIKIRI_ROOT}/bindings/web"
OUT_DIR="${PROJ}/mobile/web/mikiri"

USE_PTHREADS=0
if [[ "${1:-}" == "--pthreads" ]]; then
  USE_PTHREADS=1
fi

if ! command -v em++ >/dev/null 2>&1; then
  echo "error: Emscripten (emcc) not found in PATH. Install emsdk and source emsdk_env.sh first." >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"

EXPORTED_FUNCTIONS='[
  "_malloc","_free",
  "_mikiri_wasm_abi_version",
  "_mikiri_last_error",
  "_mikiri_model_load_bytes","_mikiri_model_load_file","_mikiri_model_destroy","_mikiri_model_info","_mikiri_model_ring_info",
  "_mikiri_ring_create","_mikiri_ring_wrap_external","_mikiri_ring_clone","_mikiri_ring_reset",
  "_mikiri_ring_position","_mikiri_ring_valid_length","_mikiri_ring_storage_bytes","_mikiri_ring_destroy",
  "_mikiri_workspace_create","_mikiri_workspace_destroy",
  "_mikiri_advance_v2","_mikiri_probe_v2",
  "_mikiri_session_create_v2","_mikiri_session_destroy","_mikiri_session_reset_hand",
  "_mikiri_session_cache_bytes","_mikiri_session_export_cache","_mikiri_session_import_cache",
  "_mikiri_session_feed_json","_mikiri_session_probe_json",
  "_mikiri_session_apply_and_project","_mikiri_session_consume_pending_riichi_json",
  "_mikiri_session_project_probe","_mikiri_session_format_external_result_json",
  "_mikiri_riichi_private_distances"
]'
EXPORTED_FUNCTIONS_COMPACT="$(echo "${EXPORTED_FUNCTIONS}" | tr -d '[:space:]')"

EXTRA_FLAGS=()
OUT_NAME="mikiri.js"
if [[ "${USE_PTHREADS}" -eq 1 ]]; then
  EXTRA_FLAGS+=(-pthread -sPTHREAD_POOL_SIZE=navigator.hardwareConcurrency)
  OUT_NAME="mikiri_mt.js"
fi

em++ -std=c++17 -O3 -msimd128 -fexceptions -fno-rtti \
  -I"${MIKIRI_ROOT}/src" \
  "${MIKIRI_ROOT}/src/mikiri/core/model.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/core/sha256.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/core/gemm.cpp" -DMIKIRI_GEMM=linear_f32_upstream \
  "${HERE}/linear_wasm_rows.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/core/runtime.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/core/c_api.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/dp_distance.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/projection.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/bots.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/mjai_session.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/session_cache.cpp" \
  "${MIKIRI_ROOT}/src/mikiri/riichi/session_c_api.cpp" \
  "${SCRIPT_DIR}/src/wasm_exports.cpp" \
  -sFORCE_FILESYSTEM=1 --pre-js "${SCRIPT_DIR}/src/config.js" \
  -sMODULARIZE=1 \
  -sEXPORT_ES6=1 \
  -sALLOW_MEMORY_GROWTH=1 \
  -sINITIAL_MEMORY=67108864 \
  -sMAXIMUM_MEMORY=1073741824 \
  -sEXPORTED_FUNCTIONS="${EXPORTED_FUNCTIONS_COMPACT}" \
  -sEXPORTED_RUNTIME_METHODS='["FS","UTF8ToString","stringToUTF8","lengthBytesUTF8","HEAP8","HEAP16","HEAP32","HEAPU8","HEAPU16","HEAPF32"]' \
  "${EXTRA_FLAGS[@]}" \
  -o "${OUT_DIR}/${OUT_NAME}"

# mikiri.json（ボットの設定）は、リポジトリの物に mjcoach が打ち方のモード用のボット T・S を足してある
# （mjcoach/play_modes.py）。公式の物で上書きしない。無い時だけ写す（その後 T・S を足すこと）
if [ ! -f "${OUT_DIR}/mikiri.json" ]; then
  cp "${MIKIRI_ROOT}/mikiri.json" "${OUT_DIR}/mikiri.json"
  echo "mikiri.json を写した。mjcoach/play_modes.py のボット T・S を足すこと（PC 版の起動時に足す ensure_bot_config と同じ）"
fi
echo "Built ${OUT_DIR}/${OUT_NAME}"
