# Concepts

## Collections and items

A **collection** is a category: todos, releases, test accounts, product links. An **item** is one entry in it, with a short title, a description a teammate can read cold, and optional fields, tags, a link and a file it describes. Items can have **sub-items**.

## Workflows

A collection can have a **workflow**: the states an item moves through (for todos: open, in progress, testing, done) and which moves are allowed. A move can have a **rule**, for example "a todo needs a changelog entry before it can be tested". The rule applies to people and agents alike.

## Work by stage and the changelog

With the `command-center` preset, **Now** holds work in flight: planning, ready for implementation, implementation, testing, on hold, ready, completed (or archived for dropped work). The **Backlog** is the Todos collection; an item is pulled into Now when work starts. The **changelog** has a row per change with a status from dev to live. Finished work in Now overflows into the changelog after a retention period (90 days unless you change it): the briefing tells your agent when some is due, and the agent asks you first. Nothing is lost, and entries in any other stage never overflow.

## Projects

When one folder holds several projects, register each one (Setup does it for you). An item belongs to a project through its `project` field, or because its file lies inside the project's folder. The Home page can show one project or all of them.

## Secrets

A secret field never holds a value. It holds a reference such as `env:STAGING_PASSWORD`, and the value stays in your environment. Agents see `••••`, and anything that leaves Keel is scrubbed of secret values.

## The briefing and the doctor

The **briefing** is the Home page: what is in flight, open and done, each project's git state, and what onboarding is pending. The **doctor** checks every file for problems and tells you exactly which file and why.
