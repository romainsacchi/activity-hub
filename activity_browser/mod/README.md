# mod

Monkey-patches and modifications to third-party libraries used by Activity Browser.

## Overview

This module contains patches and modifications to external libraries to fix bugs, add features, or adapt functionality for Activity Browser's specific needs. These modifications are applied at import time.

## Directory Structure

- **`bw2data/`** - Patches for brightway2-data (e.g. `signaled_save_compat` / `serialized_save_compat` for unsourced 4.8 save signals)
- **`bw2analyzer/`** - Patches for brightway2-analyzer
- **`bw2io/`** - Patches for brightway2-io
- **`ecoinvent_interface/`** - Patches for ecoinvent-interface
- **`premise_pathways.py`** - Keeps Premise metals diagnostics out of the Pathways activity-variable mapping writer. The scoped change preserves the source scenario mapping for other export steps.

## Key Files

- **`__init__.py`** - Imports all patched modules, replacing the original imports
- **`patching.py`** - Core patching utilities and helpers

## How It Works

When Activity Browser imports this module, it automatically imports the patched versions of external libraries. These patches are typically applied to:

1. **Fix bugs** that haven't been addressed upstream
2. **Add features** needed by Activity Browser but not available in the base libraries

## Import Pattern

Import the patches where the corresponding Brightway integration needs them:

```python
import activity_browser.mod.bw2analyzer as bw2analyzer
import activity_browser.mod.bw2io as bw2io
```

This ensures that the patched versions are used throughout the application.

## Development Notes

- Patches should be minimally invasive
- Document why each patch is needed
- Consider contributing fixes upstream when appropriate
- Test patches thoroughly as they modify external library behavior
- Keep patches up-to-date with upstream library versions

## Warning

Modifying third-party libraries can lead to maintenance challenges. Use this approach sparingly and only when:
- The issue can't be solved in Activity Browser code
- Upstream changes are not accepted or released
- The modification is essential for Activity Browser functionality

Always prefer upstream contributions over local patches when possible.
