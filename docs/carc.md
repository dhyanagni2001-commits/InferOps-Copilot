# Run on USC CARC (CPU)

This runs the web page, the API, and a small AI model together in one Slurm job. It needs no GPU, no Docker, and no Kubernetes cluster: it uses demo mode, which replays recorded failures.

You need a CARC account with a project allocation. Off campus, connect to the [USC VPN](https://www.carc.usc.edu/user-guides/quick-start-guides/anyconnect-vpn-setup) first.

## 1. Set up once

Log in with `ssh YOUR_NETID@discovery.usc.edu`, then:

```bash
git clone https://github.com/dhyanagni2001-commits/InferOps-Copilot.git
cd InferOps-Copilot
salloc --partition=debug --cpus-per-task=4 --mem=8G --time=1:00:00
./scripts/carc/setup.sh
exit
```

Put the clone in your project directory if your home directory is short on space; setup stores about 1.5 GB in `data/carc/`. If you have several projects, add `--account=YOUR_PROJECT_ID` to `salloc` and `sbatch`. `myaccount` lists them.

## 2. Check that it works

```bash
sbatch scripts/carc/inferops.job eval
squeue --me                    # wait until the job is gone
cat inferops-JOBID.log         # every case should say PASS
```

The detailed scores are saved in `evaluation/results/carc-cpu.json`.

## 3. Use it in your browser

```bash
sbatch scripts/carc/inferops.job
cat inferops-JOBID.log
```

When the log says it is running, it prints three steps: an `ssh` command to run on your own computer, the address to open (http://localhost:8081), and how to see your access token. The job stops after two hours, or when you run `scancel JOBID`.

## If something goes wrong

| Problem | Fix |
|---|---|
| `Could not resolve hostname` or `Network is unreachable` | Connect to the USC VPN and try again |
| `Invalid account or account/partition combination` | Add `--account=YOUR_PROJECT_ID` |
| A module cannot be loaded | Find the current name with `module spider python` or `module spider apptainer`, then run `export CARC_MODULES="gcc/... python/... apptainer"` before setup and `sbatch` |
| `Missing ... Run ./scripts/carc/setup.sh first` | Run setup again; it skips what is already done |
| The page says `invalid bearer token` | Paste the token from `data/carc/token` |
| The AI explanation is unavailable (`ReadTimeout`) | The node is slow: run `export LLM_TIMEOUT_SECONDS=400 AGENT_TIMEOUT_SECONDS=460` before `sbatch` |
| The AI server stopped | Read `data/carc/llama-server.log` |

## How it works

| Part | On CARC |
|---|---|
| Web page and API | One Python process on a free port, reachable only through your `ssh` tunnel |
| AI model | Qwen2.5-1.5B-Instruct (4-bit) served by llama.cpp in an Apptainer container |
| Document search | The built-in offline search |
| Access | A random token in `data/carc/token`, readable only by you |

The job asks for 8 CPUs and 8 GB, which costs about 600 SUs per hour at CARC's published rates (1 SU per CPU-minute and 1 SU per 4 GB-minute).

GitHub Actions runs these same scripts with Apptainer on every pull request. The Slurm settings and module names follow [CARC's guide](https://www.carc.usc.edu/user-guides/hpc-systems/using-our-hpc-systems/running-jobs).
