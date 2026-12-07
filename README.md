# VeriRefine Guide

This repository contains the implementation of **VeriRefine** and the scripts
to run the evaluation conditions on **RTLLM v2.0** (50 designs) and
**VerilogEval-Human v2** (156 designs) with **Claude Sonnet 4.6**.

VeriRefine refines a natural-language specification into an audited
ASTF-based intermediate representation (IR), translates the IR into Verilog,
and repairs the design against an internally generated testbench (ITB). The
ITB is derived from the specification only, and no benchmark output is ever
passed to an LLM.

---
## Citation

If you find our work useful in your research, please consider citing our paper:

```bibtex
@article{kong2026progressive,
  title={A Progressive Approach to Synthesizable RTL Design Generation Using LLMs},
  author={Kong, Xiangfei and Tabassum, Tasnim and Abdelwahab, Marwan and Zheng, Hao},
  journal={arXiv preprint arXiv:2607.18519},
  year={2026}
}
```

**Paper:** [arXiv:2607.18519](https://arxiv.org/abs/2607.18519)

## 1. Environment setup

**Step 1: create and activate a conda environment**

```bash
conda create -n verirefine python=3.11 -y
conda activate verirefine
```

**Step 2: install the Python requirements** (from the repository root)

```bash
pip install -r requirements.txt
```
This installs `anthropic` (Claude API client), `python-dotenv` (reads `.env`)
and `jsonschema` (IR schema validation).

**Step 3: install the simulation tools**

```bash
brew install icarus-verilog yosys         # macOS
sudo apt install iverilog yosys           # Ubuntu
```

**Step 4: set the Anthropic API key**

```bash
cp .env.example .env
```

Open `.env` and set your key:

```dotenv
ANTHROPIC_API_KEY=your_anthropic_api_key
VERIREFINE_MODEL=claude-sonnet-4-6
```

All runners load `.env` automatically from the repository root. The key is used
for Claude Sonnet 4.6 (`claude-sonnet-4-6`) in every LLM stage. Do not commit
`.env`; it is excluded by `.gitignore`. The tracked `.env.example` file contains
no credential and may be copied whenever a clean local configuration is needed.

**Step 5: check the tools**

```bash
iverilog -V                   # should report Icarus Verilog 13.0
yosys -V                      # optional: Yosys 0.59+110
```

Run all commands below **inside the `verirefine` environment, from the
repository root**. Each run writes to the folder given by `--out-dir`, which
is created automatically.

## 3. Repository layout

```
RTLLM2.0/                 RTLLM v2.0 benchmark (unmodified)
VerilogEval_2.0/          VerilogEval-Human v2 benchmark (unmodified)
VeriRefine_workflow/
  config.py               model, temperature, retry limits
  llm_client.py           Anthropic client and token accounting
  core/                   gen_ir (Refinement), audit/ (IR audit layers), gen_rtl (Implementation),
                          failure_analyzer, bench_utils (benchmark discovery + final verdict)
  schemas/ir_schema.json  ASTF-based IR schema (JSON Schema 2020-12)
  prompts/                IR and RTL prompt library
  internal_tb/            ITB: lib/ (harness, simulation, log digest, stimulus lint, acceptance),
                          prompts/ (plan + self-checking stimulus), tests/
  tb/                     benchmark-testbench compatibility layer and verdict rule
  runners/verirefine.py   VeriRefine and ITB-generation-only runner
  runners/vrdirect.py     VeriRefine-Direct and LLM-Direct runner
  scripts/synth_check.py  optional Yosys synthesizability check
```

## 4. Running the evaluation conditions

Use the condition-specific runners listed below:


### VeriRefine (full workflow, default)

```bash
python VeriRefine_workflow/runners/verirefine.py --benchmark rtllm        --out-dir experiments/verirefine_rtllm
python VeriRefine_workflow/runners/verirefine.py --benchmark verilog_eval --out-dir experiments/verirefine_verilogeval
```

### VeriRefine-Direct


```bash
python VeriRefine_workflow/runners/vrdirect.py --benchmark rtllm        --out-dir experiments/vrdirect_rtllm
python VeriRefine_workflow/runners/vrdirect.py --benchmark verilog_eval --out-dir experiments/vrdirect_verilogeval
```

### `--itb-gen`: ITB generation only


```bash
python VeriRefine_workflow/runners/verirefine.py --itb-gen --benchmark rtllm        --out-dir experiments/itb_rtllm
python VeriRefine_workflow/runners/verirefine.py --itb-gen --benchmark verilog_eval --out-dir experiments/itb_verilogeval
```

### `--llm-direct`: direct generation (baseline)

```bash
python VeriRefine_workflow/runners/vrdirect.py --llm-direct --benchmark rtllm        --out-dir experiments/direct_rtllm
python VeriRefine_workflow/runners/vrdirect.py --llm-direct --benchmark verilog_eval --out-dir experiments/direct_verilogeval
```

### Results

Each run writes to its `--out-dir`:

* `report.txt`: the report. Its summary at the top gives functional
  correctness; per-design results and logs follow.
* `results.json`: the same per-design results in machine-readable form.
* `rtl/<design>.v`: final RTL. `ir/<design>.json`: final IR (VeriRefine-Direct).


### Optional: synthesizability

For functionally correct designs, this runs the generic Yosys flow
(`read_verilog -sv; hierarchy -auto-top; synth`):

```bash
python VeriRefine_workflow/scripts/synth_check.py --run-dir experiments/verirefine_rtllm
```


## 5. Benchmarks and licenses

`RTLLM2.0/` and `VerilogEval_2.0/` are redistributed unmodified from their
public releases (RTLLM v2.0, Liu et al. 2024; VerilogEval v2, Liu et al. 2023)
for convenience. They remain under their original licenses.
