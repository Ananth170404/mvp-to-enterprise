# ADR 0001: One deployable app, one database

| | |
|---|---|
| Status | Accepted |
| Chapter | 1-2 |

## Context

An MVP with one developer and one customer needed to ship and change fast. Services split by team boundaries; there was one team.

## Decision

A single FastAPI application and one Postgres database. Background work runs as a separate *process* (the worker), from the same code and image.

## Consequences

Simple to run, test and deploy; one migration history. The seams that matter later (storage, queue, model provider, sign-in) are interfaces with local and AWS implementations, so they can move without a rewrite. Revisit when a part needs to scale or deploy independently, or a second team owns it.
