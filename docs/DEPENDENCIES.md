# Dependencies and licences
Made by `infra/licences.py` from the locked versions. Not legal advice.

## Read these first
| Package | Position |
|---|---|
| certifi 2026.11.20 | MPL-2.0. Used unchanged |
| docxtpl 0.20.2 | LGPL-2.1. Used unchanged as a library |
| pathspec 1.1.1 | MPL-2.0. Development only |
| psycopg 3.3.11 | LGPL-3.0. Used unchanged as a library |
| psycopg-binary 3.3.11 | LGPL-3.0. Used unchanged as a library |
| pymupdf 1.28.2 | AGPL-3.0 or a commercial licence from Artifex. Suitable while you alone use Stratum on your own server. **Decide before giving Stratum, or access to it, to anyone else**: publish the source to them, buy a licence, or replace it |
| tqdm 4.70.2 | MPL-2.0 and MIT. Used unchanged |
| LibreOffice, FFmpeg, Tesseract, ClamAV, PostgreSQL, Redis 7, Caddy, Ollama | Separate programs in their own containers or processes. Redis 7.4 and later is RSALv2 or SSPL, which allows this use |
| Language and speech models | Each has its own terms, shown in Settings, AI, where you accept them. The 3B Qwen 2.5 models are for non-commercial use, so do not use them for paid work |

## Accepted security findings
| Finding | Why it is accepted | Check again |
|---|---|---|
| Pillow 13.0.0, CVE-2026-137940 | No fixed version exists. It affects `ImageMath`, which Stratum never calls. Pillow is here only because ReportLab needs it, and Stratum passes it no uploaded images | At each upgrade: `pip-audit` |

## Totals
132 Python packages including development tools, 70 packages in the web screens, 285 Rust crates in the Windows app.

## Python
| Licence | Packages |
|---|---|
| MIT | alembic 1.20.1, annotated-doc 0.0.7, annotated-types 0.8.0, anyio 4.16.0, argon2-cffi 25.1.0, argon2-cffi-bindings 26.2.0, ast_serialize 0.13.1, attrs 26.1.0, charset-normalizer 3.5.3, click-repl 0.4.1, ctranslate2 4.9.5, execnet 2.1.2, fastapi 0.168.5, filelock 4.7.0, httptools 0.9.0, iniconfig 2.3.1, jsonschema 4.26.0, jsonschema-specifications 2025.9.1, librt 0.17.0, Mako 1.4.3, mypy 2.5.0, mypy_extensions 1.2.0, pgvector 0.5.1, pip-requirements-parser 32.0.1, platformdirs 4.16.0, pydantic 2.14.4, pydantic-settings 2.16.4, pydantic_core 2.50.5, PyOTP 2.12.5, pyparsing 3.3.4, pytest 9.2.0, pytest-cov 7.1.0, pytest-xdist 3.9.0, redis 8.2.1, referencing 0.37.0, rpds-py 2026.12.2, ruff 0.17.8, soupsieve 4.1.6, SQLAlchemy 2.1.10, tomli 2.5.0, truststore 0.10.5, typing-inspection 0.4.5, tzlocal 5.4.5, urllib3 2.8.1 |
| BSD-3-Clause | av 19.1.0, celery 5.7.0, click 8.5.1, fsspec 2026.9.0, httpcore 1.0.9, httpcore2 2.18.2, httpx 0.29.0, httpx2 2.18.2, idna 3.22, kombu 5.7.0, lxml 6.2.1, MarkupSafe 3.0.4, protobuf 7.37.1, pycparser 3.12, python-dotenv 1.2.5, starlette 1.11.2, uvicorn 0.58.0, websockets 17.4 |
| Apache-2.0 | bandit 1.9.4, CacheControl 0.15.0, coverage 7.18.0, hf-xet 1.8.2, license-expression 30.4.4, msgpack 1.2.4, opentelemetry-api 1.46.2, pip_api 0.0.35, python-multipart 0.0.37, stevedore 5.10.0, types-cffi 2.1.0.20261220, types-openpyxl 3.1.5.20261223, types-setuptools 84.2.0.20261204, tzdata 2026.6 |
| MIT; MIT License | click-didyoumean 0.3.1, et_xmlfile 2.0.0, faster-whisper 1.2.1, h11 0.16.0, openpyxl 3.1.5, packageurl-python 0.17.6, pluggy 1.7.0, python-docx 1.2.0, PyYAML 6.0.5, rich 15.0.0, six 1.17.0, watchfiles 1.3.0 |
| MIT License | beautifulsoup4 4.15.0, markdown-it-py 4.4.0, mdurl 0.1.2, onnxruntime 1.32.0, tomli_w 1.2.0 |
| Apache Software License; Apache-2.0 | cyclonedx-python-lib 11.14.0, huggingface_hub 2.8.0, py-serializable 2.2.0, requests 2.34.2, types-redis 4.6.0.20241004 |
| BSD License | Jinja2 3.1.6, olefile 0.47, prompt_toolkit 3.0.53, segno 1.6.6 |
| BSD; BSD License | amqp 5.4.2, billiard 4.3.2, vine 5.1.0 |
| BSD-2-Clause | boolean.py 5.0, Pygments 2.21.1 |
| Apache Software License | pip_audit 2.10.1, tokenizers 0.23.3 |
| LGPL-3.0-only | psycopg 3.3.11, psycopg-binary 3.3.11 |
| MPL-2.0; Mozilla Public License 2.0 (MPL 2.0) | certifi 2026.11.20 |
| MIT-0 | cffi 2.1.1 |
| BSD License; New BSD | click-plugins 1.1.1.2 |
| Apache-2.0 OR BSD-3-Clause | cryptography 51.0.1 |
| PSFL; Python Software Foundation License | defusedxml 0.7.1 |
| ISC | dnspython 2.9.2 |
| LGPL-2.1-only | docxtpl 0.20.2 |
| The Unlicense (Unlicense); Unlicense | email-validator 2.4.0 |
| Apache 2.0 | flatbuffers 26.12.11 |
| BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | numpy 2.5.5 |
| Apache-2.0 OR BSD-2-Clause | packaging 26.4 |
| Mozilla Public License 2.0 (MPL 2.0) | pathspec 1.1.1 |
| MIT-CMU | pillow 13.0.0 |
| Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License | pymupdf 1.28.2 |
| Apache Software License; BSD License; Dual License | python-dateutil 2.9.0post0 |
| BSD License; BSD license (see license.txt for details), Copyright (c) 2000-2025, ReportLab Inc. | reportlab 5.2.0 |
| Apache 2.0; Apache Software License | sortedcontainers 2.4.0 |
| MPL-2.0 AND MIT | tqdm 4.70.2 |
| Apache Software License; Apache-2.0 license | types-pyOpenSSL 24.1.0.20240722 |
| PSF-2.0 | typing_extensions 4.16.0 |
| Apache Software License; MIT License | uvloop 0.24.0 |

## Web screens
| Licence | Packages |
|---|---|
| MIT | @floating-ui/core 1.8.1, @floating-ui/dom 1.8.1, @floating-ui/utils 0.2.13, @noble/hashes 2.5.1, @tanstack/query-core 5.108.10, @tanstack/react-query 5.108.10, @tiptap/core 3.35.3, @tiptap/extension-blockquote 3.35.3, @tiptap/extension-bold 3.35.3, @tiptap/extension-bubble-menu 3.35.3, @tiptap/extension-bullet-list 3.35.3, @tiptap/extension-code 3.35.3, @tiptap/extension-code-block 3.35.3, @tiptap/extension-document 3.35.3, @tiptap/extension-dropcursor 3.35.3, @tiptap/extension-floating-menu 3.35.3, @tiptap/extension-gapcursor 3.35.3, @tiptap/extension-hard-break 3.35.3, @tiptap/extension-heading 3.35.3, @tiptap/extension-horizontal-rule 3.35.3, @tiptap/extension-italic 3.35.3, @tiptap/extension-link 3.35.3, @tiptap/extension-list 3.35.3, @tiptap/extension-list-item 3.35.3, @tiptap/extension-list-keymap 3.35.3, @tiptap/extension-ordered-list 3.35.3, @tiptap/extension-paragraph 3.35.3, @tiptap/extension-strike 3.35.3, @tiptap/extension-table 3.35.3, @tiptap/extension-text 3.35.3, @tiptap/extension-underline 3.35.3, @tiptap/extensions 3.35.3, @tiptap/pm 3.35.3, @tiptap/react 3.35.3, @tiptap/starter-kit 3.35.3, @types/react 19.3.4, @types/react-dom 19.3.0, @types/use-sync-external-store 0.0.6, cookie 1.1.1, csstype 3.2.4, fast-equals 5.4.8, linkifyjs 4.4.0, orderedmap 2.1.1, prosemirror-changeset 2.5.0, prosemirror-commands 1.7.3, prosemirror-dropcursor 1.8.4, prosemirror-gapcursor 1.4.1, prosemirror-history 1.5.3, prosemirror-inputrules 1.7.0, prosemirror-keymap 1.2.3, prosemirror-model 1.26.0, prosemirror-schema-list 1.6.1, prosemirror-state 1.4.4, prosemirror-tables 1.8.5, prosemirror-transform 1.13.1, prosemirror-view 1.45.0, react 19.3.1, react-dom 19.3.1, react-router 7.18.8, react-router-dom 7.18.8, rope-sequence 1.3.4, scheduler 0.28.0, set-cookie-parser 2.7.3, use-sync-external-store 1.7.0, w3c-keyname 2.2.8 |
| OFL-1.1 | @fontsource/geist-sans 6.0.0, @fontsource/ibm-plex-mono 6.0.0, @fontsource/source-serif-4 6.0.0 |
| Apache-2.0 OR MIT | @tauri-apps/api 2.13.0 |
| ISC | lucide-react 1.96.0 |

## Windows app
| Licence | Packages |
|---|---|
| MIT OR Apache-2.0 | aead 0.5.2, anyhow 1.0.105, base64 0.23.1, bitflags 2.13.2, block-buffer 0.10.4, block-buffer 0.12.3, camino 1.2.6, cargo-platform 0.3.5, cc 1.16.0, cfg-if 1.0.5, chacha20 0.10.2, cipher 0.4.4, cookie 0.18.4, cookie_store 0.22.1, cpufeatures 0.2.17, cpufeatures 0.3.2, crc32fast 1.5.6, crossbeam-channel 0.5.17, crossbeam-utils 0.8.23, crypto-common 0.1.7, crypto-common 0.2.2, dasp_sample 0.11.0, deranged 0.5.9, digest 0.10.7, digest 0.11.3, dirs 7.0.0, dirs-sys 0.5.0, displaydoc 0.2.7, document-features 0.2.12, dtoa 1.0.11, dyn-clone 1.0.20, erased-serde 0.4.12, fdeflate 0.3.7, find-msvc-tools 0.1.18, flate2 1.1.11, form_urlencoded 1.2.3, fs4 0.13.1, getrandom 0.2.17, getrandom 0.3.4, getrandom 0.4.4, glob 0.3.4, hashbrown 0.12.3, hashbrown 0.17.2, heck 0.5.0, html5ever 0.40.1, http 1.6.0, httparse 1.10.1, hybrid-array 0.4.16, idna 1.1.0, image 0.25.10, inout 0.1.4, itoa 1.0.19, jsonptr 0.8.2, keyboard-types 0.7.0, keyboard-types 0.8.3, keyring 3.6.3, libc 0.2.192, litrs 1.1.0, lock_api 0.4.14, log 0.4.35, markup5ever 0.40.0, mime 0.3.18, native-tls 0.2.18, notify-rust 4.19.1, num-conv 0.2.2, num-traits 0.2.19, once_cell 1.21.4, opaque-debug 0.3.1, parking_lot 0.12.5, parking_lot_core 0.9.12, percent-encoding 2.3.2, png 0.18.1, powerfmt 0.2.1, proc-macro2 1.0.109, quote 1.0.47, rand 0.10.5, rand_core 0.10.1, rand_core 0.6.4, regex 1.13.2, regex-automata 0.4.19, regex-syntax 0.8.12, rustc_version 0.4.1, rustls-pki-types 1.16.0, scopeguard 1.2.0, semver 1.0.28, serde 1.0.230, serde-untagged 0.1.9, serde_core 1.0.230, serde_derive 1.0.230, serde_derive_internals 0.29.1, serde_json 1.0.157, serde_repr 0.1.21, serde_spanned 1.1.3, serde_with 3.25.0, serde_with_macros 3.25.0, serialize-to-javascript 0.1.2, serialize-to-javascript-impl 0.1.2, servo_arc 0.5.0, sha2 0.10.9, sha2 0.11.3, shlex 2.0.1, siphasher 1.0.6, smallvec 1.16.7, socket2 0.6.7, stable_deref_trait 1.2.1, string_cache 0.11.0, string_cache_codegen 0.11.2, syn 2.0.119, syn 3.0.10, tauri-winrt-notification 0.8.1, tempfile 3.27.0, tendril 0.5.1, thiserror 2.0.24, thiserror-impl 2.0.24, time 0.3.55, time-core 0.1.9, time-macros 0.2.32, toml 1.2.3+spec-1.1.0, toml_datetime 1.1.3+spec-1.1.0, toml_parser 1.1.7+spec-1.1.0, toml_writer 1.2.0+spec-1.1.0, tray-icon 0.27.0, typeid 1.0.3, typenum 1.20.1, unicode-segmentation 1.14.0, universal-hash 0.5.1, ureq 3.6.0, ureq-proto 0.7.2, url 2.5.9, utf8-zero 0.8.1, web-time 1.1.0, web_atoms 0.3.0, windows 0.62.2, windows-collections 0.3.2, windows-core 0.62.2, windows-future 0.3.2, windows-implement 0.60.2, windows-interface 0.59.3, windows-link 0.101.0, windows-link 0.2.1, windows-numerics 0.3.1, windows-registry 0.6.1, windows-result 0.4.1, windows-strings 0.5.1, windows-sys 0.101.0, windows-sys 0.59.0, windows-sys 0.60.2, windows-sys 0.61.2, windows-targets 0.52.6, windows-targets 0.53.5, windows-threading 0.2.1, windows-version 0.1.7, windows_x86_64_msvc 0.52.6, windows_x86_64_msvc 0.53.1 |
| MIT | auto-launch 0.6.1, bytes 1.12.2, cargo_metadata 0.23.1, cfb 0.14.0, darling 0.24.1, darling_core 0.24.1, darling_macro 0.24.1, derive_more 2.1.1, derive_more-impl 2.1.1, dom_query 0.30.1, embed-resource 3.0.12, generic-array 0.14.7, ico 0.6.0, infer 0.22.0, mio 1.2.6, new_debug_unreachable 1.0.6, open 5.4.5, phf 0.14.0, phf_codegen 0.14.0, phf_generator 0.14.0, phf_macros 0.14.0, phf_shared 0.14.0, plist 1.11.0, precomputed-hash 0.1.1, quick-xml 0.42.0, rfd 0.18.0, schannel 0.1.31, schemars 0.8.22, schemars_derive 0.8.22, simd-adler32 0.3.10, strsim 0.11.1, synstructure 0.14.0, tauri-winres 0.3.7, tokio 1.55.0, tracing 0.1.45, tracing-attributes 0.1.32, tracing-core 0.1.37, urlpattern 0.6.0, vswhom 0.1.0, vswhom-sys 0.1.3, webview2-com 0.39.1, webview2-com-macros 0.8.1, webview2-com-sys 0.39.1, winnow 1.0.5, winreg 0.56.0, zmij 1.0.23 |
| Apache-2.0 OR MIT | autocfg 1.5.2, base64ct 1.8.3, bit-set 0.11.1, bit-vec 0.10.2, cargo_toml 1.0.1, chacha20 0.9.1, chacha20poly1305 0.10.1, const-oid 0.10.3, ctor 1.0.15, der 0.8.3, equivalent 1.0.3, fastrand 2.5.0, global-hotkey 0.8.0, idna_adapter 1.2.2, indexmap 1.9.3, indexmap 2.15.0, muda 0.22.3, pem-rfc7468 1.0.0, pin-project-lite 0.2.19, poly1305 0.8.0, rustc-hash 2.1.5, tauri 2.13.1, tauri-build 2.8.1, tauri-codegen 2.8.1, tauri-macros 2.8.1, tauri-plugin 2.8.1, tauri-plugin-autostart 2.7.0, tauri-plugin-global-shortcut 2.4.1, tauri-plugin-notification 2.8.1, tauri-plugin-opener 2.7.3, tauri-plugin-single-instance 2.5.5, tauri-runtime 2.13.1, tauri-runtime-wry 2.14.0, tauri-utils 2.11.1, utf8_iter 1.1.0, utf_types 1.0.0, uuid 1.30.0, window-vibrancy 0.8.1, wry 0.58.2, zeroize 1.9.2 |
| Unicode-3.0 | icu_collections 2.4.0, icu_locale_core 2.4.0, icu_normalizer 2.4.0, icu_normalizer_data 2.4.0, icu_properties 2.4.0, icu_properties_data 2.4.0, icu_provider 2.4.0, litemap 0.8.3, potential_utf 0.1.6, tinystr 0.8.5, writeable 0.6.4, yoke 0.8.4, yoke-derive 0.8.4, zerofrom 0.1.8, zerofrom-derive 0.1.8, zerotrie 0.2.5, zerovec 0.11.9, zerovec-derive 0.11.7 |
| Unlicense OR MIT | aho-corasick 1.1.5, byteorder 1.5.1, byteorder-lite 0.1.0, jiff 1.1.1, jiff-core 1.1.1, jiff-static 1.1.1, jiff-tzdb 1.0.0, jiff-tzdb-platform 1.0.0, memchr 2.8.4, winapi-util 0.1.11 |
| MPL-2.0 | cssparser 0.38.0, cssparser-macros 0.7.1, dtoa-short 0.3.5, option-ext 0.2.0, selectors 0.41.0 |
| BSD-3-Clause | alloc-no-stdlib 3.0.0, alloc-stdlib 0.3.0, subtle 2.6.1 |
| MIT/Apache-2.0 | ident_case 1.0.1, json-patch 5.0.0, version_check 0.9.5 |
| Apache-2.0 | cpal 0.18.2, tao 0.38.0 |
| Zlib | foldhash 0.2.0, zlib-rs 0.6.10 |
| MIT OR Zlib OR Apache-2.0 | miniz_oxide 0.8.9, miniz_oxide 0.9.1 |
| BSD-3-Clause OR Apache-2.0 | moxcms 0.8.2, pxfm 0.2.4 |
| MIT OR Apache-2.0 OR Zlib | raw-window-handle 0.6.2, static_vcruntime 3.0.0 |
| Unlicense/MIT | same-file 1.0.6, walkdir 2.5.1 |
| 0BSD OR MIT OR Apache-2.0 | adler2 2.0.1 |
| BSD-3-Clause AND MIT | brotli 9.1.6 |
| BSD-3-Clause/MIT | brotli-decompressor 6.4.2 |
| Zlib OR Apache-2.0 OR MIT | bytemuck 1.25.2 |
| Apache-2.0 AND MIT | dpi 0.1.2 |
| CC0-1.0 OR MIT-0 OR Apache-2.0 | dunce 1.0.5 |
| Apache-2.0 / MIT | fnv 1.0.7 |
| (MIT OR Apache-2.0) AND Unicode-3.0 | unicode-ident 1.0.27 |
| CDLA-Permissive-2.0 | webpki-root-certs 1.0.12 |
