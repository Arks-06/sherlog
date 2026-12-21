import json
import time
from pathlib import Path

# Path to the live flagd configuration
FLAGD_PATH = Path("infra/vendor/opentelemetry-demo/src/flagd/demo.flagd.json")

def toggle_feature_flag(fault_name: str, variant: str = "on"):
    """
    Programmatically injects or resolves an application-layer fault.
    variant: 'on' to inject the fault, 'off' to heal it.
    """
    if not FLAGD_PATH.exists():
        raise FileNotFoundError(f"Flag configuration not found at {FLAGD_PATH}")

    # Read the current live state
    with open(FLAGD_PATH, "r") as f:
        config = json.load(f)

    # Locate the fault and flip the variant
    if "flags" in config and fault_name in config["flags"]:
        config["flags"][fault_name]["defaultVariant"] = variant
    elif fault_name in config:  # Fallback depending on exact flagd version schema
        config[fault_name]["defaultVariant"] = variant
    else:
        raise KeyError(f"Fault '{fault_name}' not found in configuration.")

    # Overwrite the file to trigger the flagd hot-reload
    with open(FLAGD_PATH, "w") as f:
        json.dump(config, f, indent=2)
    
    status = "INJECTED" if variant == "on" else "HEALED"
    print(f"[{status}] {fault_name}")

if __name__ == "__main__":
    # Test the automated injection
    print("Starting automated fault injection cycle...")
    
    toggle_feature_flag("productCatalogFailure", "on")
    print("Waiting 60 seconds for Prometheus to register the error spike...")
    time.sleep(60)
    
    toggle_feature_flag("productCatalogFailure", "off")
    print("Fault healed. System returning to normal.")