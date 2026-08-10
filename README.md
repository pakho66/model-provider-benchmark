# 模型供应商基准

> 用可复核的目录、价格、稳定性与协议证据，为模型调用选择主用和备用链路。

这是一套 Codex Skill 与无第三方依赖的探测脚本。它不把供应商宣传页或一次成功当成结论，而是把“密钥是否可用、模型是否可见、实际计费、短期稳定性、工具与流式协议”拆成可复查的步骤。

## 适合什么场景

- 对比多个 OpenAI 兼容接口的模型目录与实际价格。
- 为应用选择主供应商、同档降级模型与备用供应商。
- 在接入前验证流式、工具调用、Responses 或 Anthropic Messages 兼容性。

## 评测原则

- 先做免费或只读的目录、价格查询，再决定是否付费短测。
- 付费请求需要用户明确授权，并限制为最短、最少轮次。
- 不记录模型回答正文，也不写入或回显密钥。
- 未验证实际上游身份的模型，只按接口返回标识描述。

## 快速开始

只读查询模型目录与定价：

```powershell
$env:PROVIDER_API_KEY = '仅在当前终端设置'
python scripts\probe_openai_provider.py `
  --base-url 'https://provider.example.com' `
  --api-key-env PROVIDER_API_KEY `
  --pricing-url '/api/pricing'
```

需要发起三轮最小聊天请求时，加入 `--probe-model`、`--rounds 3` 与 `--allow-paid-probes`。完整判定标准和兼容性开关见 [SKILL.md](SKILL.md)。

## 输出应包含

- 可见模型与计费口径
- 可复核的价格、稳定性与协议结果
- 已验证与未验证项
- 推荐、降级与故障切换顺序

## 目录

- [SKILL.md](SKILL.md)：完整评测流程
- [scripts/probe_openai_provider.py](scripts/probe_openai_provider.py)：探测脚本
- [references/evaluation-standard.md](references/evaluation-standard.md)：评分与报告标准

## 许可证

本项目采用 [MIT License](LICENSE)。
