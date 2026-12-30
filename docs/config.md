# Configuration validation

A plugin can declare a synchronous validator through PluginMeta.config or its
conventional Config attribute. The minimal ConfigValidator protocol is:

```python
class ConfigValidator(Protocol):
    def validate(self, value: object) -> object: ...
```

The method returns the normalized value directly, including None or False, or
raises an exception. The core does not interpret a schema-specific result envelope.
A validator instance or class with a static/class method works; a plain validator
function needs a small object adapter. No schema library is required.

```python
from deepseek_cordis import PluginMeta, ValidationError, ValidationIssue, plugin_meta


class PortConfig:
    def validate(self, value: object) -> object:
        if not isinstance(value, dict):
            raise ValidationError([ValidationIssue("expected an object")])
        port = value.get("port", 8080)
        if not isinstance(port, int) or isinstance(port, bool) or port <= 0:
            raise ValidationError([ValidationIssue("expected a positive integer", ("port",))])
        return {**value, "port": port}


@plugin_meta(PluginMeta(config=PortConfig()))
def server(ctx, config):
    print(config)
```

## Activation and ownership

Mounting checks that the declaration exposes callable `validate(value)` before
allocating a Fiber. It captures that callable for the mount. The Fiber takes its
service snapshot before publishing LOADING, so even an immediate `update()` can
read declared requirements. Activation validation runs after the loading checkpoint,
just before setup or class construction, under the mount's `current_context()`.
A PENDING mount does not validate. Disposing before activation skips its validation.

Every activation, including restart and service restoration, validates the retained
raw input again. While an activation target exists, `Fiber.update(config)` validates
before replacing the input or emitting `internal/commit`. This includes updates from
an UNLOADING observer during restart. Rejection leaves both the raw and running
configuration unchanged. Without a target, validation is deferred to the next load.
See [updating configuration](lifecycle.md#updating-configuration).

`Fiber.raw_config` preserves input identity and may be assigned without triggering
a reload, including after disposal. `Fiber.config` holds the original mount input
until validation first succeeds, then retains the last successful resolution.
`Fiber.effective_config` is
`None` before first publication and then identifies the configuration passed to the
latest activation, or a later update that was applied in place.
If a later validation fails, the last successful config remains inspectable.
Constructors, setup and Service.config receive the resolved value by identity.
Without a validator, raw input passes unchanged. Input is not copied or frozen;
validators that mutate it also change the input used on later activations.

Each mount uses its own validator even when the runtime is shared. Runtime.metadata
continues to describe the first mount, while Fiber.plugin_meta describes each mount.
The callable is captured at mounting; replacing the validator's validate attribute
later does not replace that mount's callable. Mutable validator state still follows
ordinary Python identity semantics.

If activation validation fails, the Fiber skips setup, drains owned resources and
enters FAILED. Awaiting it rethrows the same error. The registry record remains
until disposal, allowing recovery through `update()`; restart alone does not retry.
Validator exceptions retain their types;
ValidationError is the structured error an adapter can choose to raise. Its immutable
ValidationIssue entries include a message and copied field/index path, aggregated
as `invalid config` diagnostics. This does not use CordisError misuse codes.

Validation must be synchronous. Awaitable results fail with TypeError. Newly returned
native coroutines are closed to avoid unawaited-coroutine leaks; external Futures
and Tasks are not cancelled or adopted. Validators should not launch background work.
A validator that invalidates its Fiber cannot publish resolved config or run setup
for the stale epoch. `Fiber.resolve_config(candidate)` runs the candidate through
the `internal/config` waterfall and validator without changing raw, effective or
running configuration.

## Boundaries

This is a Python adaptation of Harness's synchronous Standard Schema boundary.
Defaults and transformations belong to validator implementations. Optional Pydantic,
dataclass and other schema adapters remain separate future work. There is no automatic
Standard Schema envelope, JavaScript symbol brand or library-specific conversion.

`internal/commit` reports raw input for persistence, not proof that activation succeeded.
For pending and failed mounts the input may not have been validated yet. The loader does
not persist it, and loader expression evaluation remains future work. Operation intercept
config uses explicit Service.resolve_intercept/merge_intercept; plugin validators do not
automatically validate or merge those layers. No discovery, hot reload or configuration
file reader is introduced in this phase.

Run `uv run python examples/config_validation.py`. See
[ADR 0011](adr/0011-config-validation.md) and [compatibility](compatibility.md).
