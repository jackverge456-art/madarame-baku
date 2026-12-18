# Product

<!-- impeccable:product-schema 1 -->

> Inferred from the codebase. Not confirmed with the owner. Correct any line that is wrong.

## Platform

web

## Users
- Assumed: server Administrators (Discord members with the Administrator permission) who configure the bot. [inferred]

## Product Purpose
- A Discord currency bot with work, daily, games, shop, pets and trading. The web dashboard lets admins tune cooldowns, bet limits, prices and the shop. [inferred from dashboard/server.py]

## Positioning
- Settings mirror the bot's real command tree, so the dashboard and in-Discord help can't disagree. [inferred]

## Operating Context
- Used in a browser, on desktop mostly, occasionally on a phone, alongside Discord. [inferred]

## Capabilities and Constraints
- Admin-only pages: cooldowns, bet limits, shop prices and roles, custom pets, audit logging. [stated in code]
- Base rate is the per-server payout unit (default 100). Work, daily and prices scale from it. [from README]

## Brand Commitments
- Currency symbol is a Discord custom emoji, rendered from the server's own settings. [stated in code]

## Product Principles
- Settings should be legible at a glance and safe to change. [inferred]
- Accessibility: WCAG AA contrast for text. [inferred from the redesign request]

## Accessibility & Inclusion
- Target: WCAG 2.2 AA for text contrast and visible focus. [inferred]
