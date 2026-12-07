"""Reject any deployment plan that changes more than the three container images."""

import copy
import json
import sys

ALLOWED = {
    "google_cloud_run_v2_service.api": ("template", 0, "containers", 0, "image"),
    "google_cloud_run_v2_job.admin": ("template", 0, "template", 0, "containers", 0, "image"),
    "google_cloud_run_v2_job.scheduled": ("template", 0, "template", 0, "containers", 0, "image"),
}


def without_image(value, path):
    result = copy.deepcopy(value)
    cursor = result
    for key in path[:-1]:
        cursor = cursor[key]
    del cursor[path[-1]]
    return result


def main():
    with open(sys.argv[1], encoding="utf-8") as plan_file:
        plan = json.load(plan_file)
    if not plan.get("complete", True) or plan.get("errored", False):
        raise SystemExit("Refusing incomplete or errored plan")
    for resource in plan.get("resource_changes", []):
        change = resource["change"]
        if change["actions"] == ["no-op"]:
            continue
        address = resource["address"]
        path = ALLOWED.get(address)
        if path is None or change["actions"] != ["update"]:
            raise SystemExit(f"Refusing unexpected resource change: {address}: {change['actions']}")
        try:
            before = without_image(change["before"], path)
            after = without_image(change["after"], path)
        except (KeyError, IndexError, TypeError):
            raise SystemExit(f"Unexpected resource structure: {address}") from None
        if before != after:
            raise SystemExit(f"Refusing non-image changes to {address}")
        print(f"Allowed image update: {address}")
    print("Plan contains only allowed image updates.")


if __name__ == "__main__":
    main()
