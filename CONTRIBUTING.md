# Contributing

Keel is not open for contributions yet (M0, private). This file records how it will work.

- Most contributions are plugins, not core changes. Core changes start with an issue and a short decision record.
- Every pull request must pass CI: lint, format, type check, tests, and the secret scan.
- A pull request says what it does, which safety tier its tools use (read, write, outbound, action), what tests and docs it adds, and whether an AI model wrote it. Keep it small.
- AI-assisted pull requests are welcome and are reviewed by a person; plugin code runs on other people's machines.
- Never include secrets, real accounts, company names or internal URLs. Use fake data.
