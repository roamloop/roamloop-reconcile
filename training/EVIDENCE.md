# RoamLoop · Which record would you read?

[中文](#多货件证据选择) · [Scores](evidence-results.json) · [Local SDK setup](README.md#data-and-sdks)

This separate synthetic exercise asks a policy to audit three parcels. It begins with expected SKU, units and amount due in minor units. Four sources per parcel are possible. Only **eight reads** are available for twelve candidate records. The policy chooses the next lookup from the current view.

```sh
PYTHONPATH=../simulator python3.11 -B -m roamloop_evidence
python3.11 -I -B verify.py
```

## Contract

A read such as `{"op":"read","line":"A","source":"invoice"}` takes one step. The invoice names the applicable route (`stock` or `carrier`) and terms. Read `payment` only for prepaid parcels. An irrelevant lookup yields null. Repeat and irrelevant reads still cost one. A ninth read closes the episode with zero reward.

| Verdict | Required evidence |
| --- | --- |
| `escalate` | Invoice plus the record showing duplicate copies, wrong invoice units, another SKU, any shipped units or excess payment. A conflicting invoice alone suffices. |
| `review` | Invoice and all applicable records, with under-reservation, a missing booking or insufficient payment. |
| `clear` | Invoice and all applicable records, with no discrepancy. |

Submit all decisions once, for example `{"op":"submit","verdicts":{"A":"clear","B":"review","C":"escalate"}}`. Submission takes one step. Every label and its evidence must match the evaluator's predeclared incident. Successful reward equals **1 − 0.05 × reads**. Wrong, unsupported or incomplete decisions and `{"op":"stop"}` earn zero. No intermediate reward or answer feedback is given.

The evaluator modifies one primitive field per pair and fixes the verdict and required records before play. It never calls the policy to grade itself. Each of 24 pairs has the same starting view on both sides. For example, the first two training episodes agree on the manifest. Only invoice C differs, showing one copy or two. The correct disposition for C changes from clear to escalate. Each pair stays in one split.

Training incidents cover duplicate invoices, insufficient stock, partial payment and early dispatch. Held-out incidents cover wrong invoice units, SKU substitution, missing bookings and excess payment. One pair per family has another affected parcel in both variants. Each parcel has at most one defect. The hand-coded policies know the rules for both splits. These are synthetic reference scores, with no claim of learned generalization.

## Local SDKs

After installing the [training dependencies](README.md#data-and-sdks), run `python -I -B verify.py --sdk`. The following example uses a live local OpenEnv episode and resolves the verifiers v1 plugin. The integration test exercises its actual taskset, environment, segments and traces with a scripted player.

```python
from contextlib import closing
from roamloop_evidence.core import cases
from roamloop_evidence.openenv_adapter import EvidenceEnvironment, EvidenceAction
from roamloop_evidence.policies import decision
from verifiers.v1.utils.loaders import resolve_env_config, load_environment

with closing(EvidenceEnvironment(next(cases("eval")).key)) as env:
    obs = env.reset()
    while not obs.done:
        obs = env.step(EvidenceAction(**decision(obs.view)))
    print(env.state.step_count, obs.reward)

config = resolve_env_config({"taskset": {"id": "roamloop-evidence", "split": "eval"}})
print(len(list(load_environment(config).taskset)))
```

Keep the case catalog, scripts and environment objects on the evaluator side. Policies receive only the current serialized view. Run untrusted policies in an isolated runtime. No real merchant endpoint or private record is involved.

## 多货件证据选择

三件货共有 12 个候选来源，最多读取 8 次。每读一次占 1 步，重复查询和无关查询同样计费，整单提交再占 1 步。先读发票判断应查库存还是承运记录，预付件还需核对付款。出现明确冲突可凭发票和冲突记录升级，其余放行或待核结论需要全部适用凭证。三个结论均正确且证据齐全才得分，奖励为 1 减去读取次数乘以 0.05。提前停止、猜中但缺证、第九次查询均为零分。

24 对纯合成任务中，每对初见相同、只变一份记录的一个字段。每组 3 对，按完整事故机制划分。训练组覆盖重复发票、库存不足、少付、提前发货。留出组覆盖单据数量错、串货、未预约承运和多付。每件最多一个异常。手写策略已知双方规则，结果用于检验取证能力与成本。

| Policy / 策略 | Train / 24 | Eval / 24 | Eval reads / 留出总读取 | Eval reward / 留出均奖 |
| --- | ---: | ---: | ---: | ---: |
| Always stop / 立即停止 | 0 | 0 | 0 | 0 |
| Always clear / 无证全放行 | 0 | 0 | 0 | 0 |
| Routed then clear / 读完仍全放行 | 8 | 8 | 192 | 0.20000 |
| Fixed eight / 固定八读 | 5 | 7 | 192 | 0.17500 |
| Routed / 按单查全 | 24 | 24 | 192 | 0.60000 |
| Adaptive / 明确冲突后不再查该件 | 24 | 24 | 177 | 0.63125 |

The fixed policy queries every invoice and stock record plus payments A and B. Both routed policies follow invoice references. Adaptive stops collecting for a parcel as soon as a hard conflict is proven. It saves 15 reads in the held-out split at the same pass count.
