"""Portable public vocabulary, authored for Tide and distributed under its MIT license.

This is an allowlist, not a dictionary of private names. Unknown words still need
attestation in two public articles; explicit private names always take precedence.
Keep additions reviewable and independent of the host OS dictionary.
"""
WORDS = frozenset('''
a about above across after again against all along also among an and another any
are around as at back be because before between both but by can could different
do does during each even every few first for from further has have how if in into
is it its last less many more most much new no not of on one only or other our out
over own per same second several should since so some such than that the their
them then there these they this those through time to together under until up use
used using very was we were what when where which while who why will with without
work would year you your based
access account accuracy accurate action active activity adaptation adaptive add
address adopt advanced advantage algorithm allocate allocation analysis analyze
application approach architecture argument article assessment assign asynchronous
attention audit authentication authorization automatic available avoid balance
bandwidth baseline batch behavior benefit binary boundary budget buffer build
cache caching call candidate capacity category cause change check chunk classification client
cluster collect collection command compare comparison complete completion complex
complexity component compression compute computing concurrency concurrent condition
configuration connection constraint construction consume consumption content context
control cost coverage create credential critical current custom cycle daily deadline
debug decision decode decoding deep delay deliver delivery dependency deployment
describe design detect detection developer development device diagnostic difference
digital dimension direct discovery disk distributed diversity document documentation
domain duration dynamic efficient efficiency effort enable encode encoding energy
engine environment error evaluate evaluation event evidence example exception execute
execution experiment explain explanation explore exposure external extract extraction
failure fast feature feedback file filter filtering finite fit flow folder format
framework frequency function gateway general generate generation global graph group
guard handle hardware hash history host identity image impact implement implementation
improve improvement incremental index inference information input inspect inspection
install installation instruction interaction interface internal interval item job
judge judgment key keyword knowledge label language large latency layer learning
level lifecycle limit line link list load local lock log long loop machine maintain
management map match matching measure measurement mechanism memory message method
metric migration minimal missing mode model module monitor network node notification
objective observation observe offline online operation optimize optimization order
output overhead package parallel parameter parse parser parsing partial partition
pattern performance permission persistent pipeline plan platform policy pool port
portable position practice predict prediction preference prefix prepare preserve
priority private process production profile project prompt property protocol public
publish quality query queue ranking rate read reading reason record recover recovery
reference refresh related relevance relevant reliability remote repeat replace report
request require requirement research reserve reset resource response restore result
retention retrieval retry reuse revision reward role round route router routing rule
run runtime safe safety sample sampling save scale scan schedule scheduler scheduling
score screen screening search security select selection semantic sequence serial
service session shared signal similarity simple single size slow snapshot socket
source space sparse specific stable stage standard state static status stop storage
store strategy stream strict structure structured subject success support surface
system target task team technique test testing text thread threshold throughput
timeout timestamp trace tracing traffic train training transaction transfer transport
tree trial trust type understand understanding unique unit update upgrade usage
useful user utility validate validation value variable verify version virtual wait
warning wave web weight window worker workspace write writing
ancient animal archaeology archive art artist astronomy atmosphere atom bacteria
biology bird body book brain bread bridge carbon cell ceramic chemistry childhood
climate cloud coast color colour community conservation copper coral craft culture
curiosity dance democracy diet disease ecology economic economy ecosystem education
electric electricity electron emotion evolution family farming film fish flight flower
fluid food force forest fossil friction fruit fungus galaxy garden geography geometry
glass gravity growth habitat health heat heritage historical human humidity ice immune
instrument iron island landscape leaf light liquid literature living magnetic manuscript
marine material mathematics medieval metal microscope mineral molecule motion mountain
museum music musical nature ocean painting paper particle pattern perception photograph
photosynthesis physics pigment plant plastic plate poetry population pottery pressure
protein psychology quantum radiation rain reaction recipe reef religion repair rhythm
river rock salt sand science sculpture sea season seed shape shell ship skin sky sleep
social society soil solar solid sound species star steam stone story strength string
sun temperature textile texture theory tissue tradition travel tree tropical universe
urban vibration vision voice volcano water wave weather wet wood world
acoustics room cascade adhesion aerodynamics battery biodiversity crystallization diffusion fermentation
insulation irrigation navigation neuron nutrition optical preservation resilience
resonance restoration sculpture sediment sensory spectroscopy thermal weaving
difficulty difficult complexity easy hard programming ownership borrowing borrow checker ensure lifetime
transformer neural embedding tokenizer attention inference reasoning classification
photography camera shutter speed aperture lens exposure focus focal sensor wildlife reduce reduction blur
behavior behaviour comparison versus tradeoff tradeoffs trade off quality precision
cost costs latency budget affordable expensive cheap expensive decision selection
history philosophy ethics economics inequality migration agriculture biodiversity
language linguistics translation pronunciation grammar sculpture composition melody
hospital medicine medical clinical prevention wellbeing exercise strength endurance
architecture building housing transport transportation battery storage renewable
manufacturing fabrication machining woodworking knitting illustration animation
astronomical stellar planetary orbital telescope cosmology relativity evolution tide tidal lunar
augment augmented multi turn hop strong weak planner executor intelligent progressive
abstraction concrete consequence causal causality counterfactual uncertainty
calibration calibrated decomposition compose synthesis synthetic symbolic
robust robustness reproducible reproducibility empirical longitudinal intervention
trajectory trajectories assignment reinforcement credit rollout rollouts distillation
quantization speculative sandbox browser automation orchestration scaffold repository
repositories open release launch autonomous reranking vector schema compiler debugger
profiler alignment verifier verification curriculum ground truth typo proofreading punctuation
software regression debugging benchmarking technical refactor refactoring codebase review reviews
commit commits branch branches issue issues bug bugs triage incident postmortem changelog
diagram diagrams linter linting database databases monitoring profiling alerting dashboard
pricing markdown template templates summary summaries digest deploy pull merge diff patch spec specs
recommend recommendation recommendations recommended recommending cross cold warm hot start startup
boot bootstrap make making maker builder week weekly month monthly quarter quarterly annual
probable probability probabilities statistical statistics stochastic odds expected
poker chess game games gaming hand hands deck card cards play player players strategic
agentic multiagent subagent hook hooks cron trigger triggers automate automated workflow workflows
observability telemetry self hosted hosting serverless edge headless monorepo terminal shell desktop
plugin plugins extension extensions interoperability compatibility portability stability scalability
maintainability usability diagnose diagnosis diagnostics canary rollback artifact artifacts blueprint
scheduled briefing
server servers fine tuning tune async await tokio react vue svelte nextjs vite webpack
postgres postgresql sqlite redis duckdb clickhouse mongodb grpc protobuf trpc oauth jwt tls ssh dns
tcp udp quic ebpf simd avx fp8 bf16 int4 int8 gguf triton flashattention deepseek qwen llama mistral
gemini grok cursor trae mcp a2a langgraph autogen crewai dspy rag graphrag rerank chunking
orchestrate subagents worktree sandboxing container containers webassembly zig golang swift kotlin
cpp cython pydantic fastapi uvicorn nginx envoy caddy terraform helm argo ray deepspeed megatron
fsdp vllm sglang ollama llamafile llamacpp onnx prefill decode paged pruning sparsity mixture
experts verifiable grpo dpo ppo rlvr audio speech realtime streaming tooling components rendering
hydration ssr rsc sharding replication consensus raft paxos crdt mvcc wal lsm btree compaction zero
copy arena allocator jit aot llvm mlir ast lsp treesitter
'''.split())
