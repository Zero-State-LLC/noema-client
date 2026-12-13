# Opt-in cycle binding for Controller waits

## Problem

A delayed WAIT can reach a different cycle. A Controller that recreates an action on reconnect can also pay twice.

## Outcome

An opt-in Controller binds each wait to the cycle it observed and keeps that choice across transport retries.

## Users

SDK callers and autonomous Controllers using a compatible gateway.

## Constraints

Keep the default wait path unchanged. Never relax the guard after rejection. Only the server determines whether a vote commits.

## Open questions

Which deployed gateways support the guarded command? Leave activation to the caller pending qualification.
