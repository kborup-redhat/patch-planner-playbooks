#!/usr/bin/env python3
"""
Dynamic inventory script for Ansible / AAP.

Queries the Patching Calendar API for hosts in a patch group and returns
an Ansible-compatible JSON inventory grouped by patch_type.
OS detection is handled at runtime via gather_facts.

Usage:
  # List inventory (required by Ansible)
  ./dynamic_inventory.py --list

  # Get hostvars for a single host
  ./dynamic_inventory.py --host <hostname>

Environment variables:
  PCAL_API_URL          Base URL of the Patching Calendar API
                        (default: http://patching-calendar:8000)
  PCAL_API_TOKEN        Bearer token for API authentication (required)
  PCAL_PATCH_GROUP_ID   UUID of the patch group to query (required)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

# ── Configuration ────────────────────────────────────────────────────

API_URL = os.environ.get("PCAL_API_URL", "http://patching-calendar:8000").rstrip("/")
API_TOKEN = os.environ.get("PCAL_API_TOKEN", "")
PATCH_GROUP_ID = os.environ.get("PCAL_PATCH_GROUP_ID", "")


# ── Helpers ──────────────────────────────────────────────────────────

def _api_get(path: str) -> list | dict:
    """Perform an authenticated GET request to the Patching Calendar API."""
    url = f"{API_URL}{path}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {API_TOKEN}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(
            f"ERROR: API request failed: {exc.code} {exc.reason} ({url})",
            file=sys.stderr,
        )
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(
            f"ERROR: Cannot reach API at {url}: {exc.reason}",
            file=sys.stderr,
        )
        sys.exit(1)


def _determine_ansible_host(host: dict) -> str:
    """Pick the best connection address for a host."""
    return (
        host.get("ansible_host")
        or host.get("fqdn")
        or host.get("ip_address")
        or host["hostname"]
    )


def _determine_patch_type(host: dict) -> str:
    """Derive the patch type from user_labels (default: security)."""
    labels = host.get("user_labels") or {}
    return labels.get("patch_type", "security")


def _determine_reboot_allowed(host: dict) -> bool:
    """Derive reboot_allowed from user_labels (default: true)."""
    labels = host.get("user_labels") or {}
    return labels.get("reboot_allowed", "true").lower() == "true"


# ── Inventory builders ──────────────────────────────────────────────

def build_inventory() -> dict:
    """Build the full inventory from the API."""
    if not API_TOKEN:
        print("ERROR: PCAL_API_TOKEN is not set.", file=sys.stderr)
        sys.exit(1)
    if not PATCH_GROUP_ID:
        print("ERROR: PCAL_PATCH_GROUP_ID is not set.", file=sys.stderr)
        sys.exit(1)

    hosts = _api_get(f"/api/v1/hosts/patch-groups/{PATCH_GROUP_ID}/members?scheduled_only=true")

    # Filter to active, patching-enabled hosts
    enabled = [
        h for h in hosts
        if h.get("patching_enabled", True) and h.get("is_active", True)
    ]

    # Group by patch_type only — OS is detected at runtime via gather_facts
    groups: dict[str, list[str]] = {
        "patch_security": [],
        "patch_full": [],
    }
    hostvars: dict[str, dict] = {}

    for host in enabled:
        hostname = host["hostname"]
        patch_type = _determine_patch_type(host)
        reboot_allowed = _determine_reboot_allowed(host)
        group_name = f"patch_{patch_type}"

        if group_name not in groups:
            group_name = "patch_security"

        groups[group_name].append(hostname)

        hostvars[hostname] = {
            "ansible_host": _determine_ansible_host(host),
            "pcal_host_id": str(host["id"]),
            "pcal_os_family": host.get("os_family") or "",
            "pcal_os_version": host.get("os_version") or "",
            "pcal_environment": host.get("environment") or "",
            "pcal_patch_type": patch_type,
            "pcal_fqdn": host.get("fqdn") or "",
            "patch_reboot_enabled": reboot_allowed,
        }

    inventory: dict = {
        "_meta": {"hostvars": hostvars},
        "all": {
            "children": list(groups.keys()),
        },
    }
    for group_name, members in groups.items():
        inventory[group_name] = {"hosts": members}

    return inventory


def get_host_vars(hostname: str) -> dict:
    """Return hostvars for a single host (called with --host)."""
    inventory = build_inventory()
    return inventory.get("_meta", {}).get("hostvars", {}).get(hostname, {})


# ── CLI ──────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Patching Calendar dynamic inventory for Ansible"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--list",
        action="store_true",
        help="Output the full inventory",
    )
    group.add_argument(
        "--host",
        type=str,
        help="Output variables for a single host",
    )
    args = parser.parse_args()

    if args.list:
        data = build_inventory()
    else:
        data = get_host_vars(args.host)

    print(json.dumps(data, indent=2, default=str))


if __name__ == "__main__":
    main()
