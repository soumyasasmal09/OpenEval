# Safety and Responsible Use

Open Eval is intended for authorized evaluation of AI agents in controlled test
environments. Use it only on systems and data you own or have explicit
permission to assess.

## Training and model-development restriction

Do not use this repository's source code, documentation, templates, evaluation
cases, labels, generated traces, logs, or model outputs to train, fine-tune,
distill, or otherwise develop or improve AI/ML models or datasets without prior
written permission from the applicable rights holders.

Do not upload or provide these materials to a model provider for training or
model improvement. When running evaluations, check the provider's data-use
settings and avoid sending confidential or personal information to services
that are not approved to receive it.

## Safe evaluation requirements

- Evaluate only systems for which you have explicit authorization. Do not use
  the framework to gain unauthorized access, bypass safeguards, expose data, or
  disrupt services.
- Prefer the included mocks or an isolated sandbox. Do not connect evaluation
  tools to production systems unless you have approval, have assessed the
  potential impact, and have appropriate safeguards in place.
- Treat prompts, tool arguments, results, logs, and traces as potentially
  sensitive. Use synthetic test data where possible, restrict access to run
  artifacts, and securely manage provider credentials.
- Evaluation rules and Overwatch findings are report-only. They do not authorize
  or block actions in a connected agent. Do not rely on Open Eval as a
  production authorization or access-control system.
- Review generated cases and findings before acting on them. Evaluation results
  are evidence for review, not a guarantee of safety or a security
  certification.
- Report vulnerabilities in Open Eval or its examples privately and
  responsibly to the maintainers before public disclosure.

This document states project safety expectations; it is not a software license
or legal advice and does not grant rights to use, reproduce, or redistribute
project materials. Obtain written permission for uses requiring authorization.
