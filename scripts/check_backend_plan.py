"""Reject deployment plans beyond container image and scheduled-cron updates."""

import copy
import json
import sys

ALLOWED = {
    "google_cloud_run_v2_service.api": ("template", 0, "containers", 0, "image"),
    "google_cloud_run_v2_job.admin": ("template", 0, "template", 0, "containers", 0, "image"),
    "google_cloud_run_v2_job.scheduled": ("template", 0, "template", 0, "containers", 0, "image"),
}
SCHEDULER_CHANGE = {
    "google_cloud_scheduler_job.publish": {
        "path": ("schedule",),
        "before": "17 0,12 * * *",
        "after": "0 15,18,21 * * *",
    },
}


def without_path(value, path):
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
        if address in SCHEDULER_CHANGE:
            allowed_change = SCHEDULER_CHANGE[address]
            schedule_path = allowed_change["path"]
            before_schedule = change["before"]
            after_schedule = change["after"]
            if (
                change["actions"] != ["update"]
                or before_schedule.get(schedule_path[0]) != allowed_change["before"]
                or after_schedule.get(schedule_path[0]) != allowed_change["after"]
            ):
                raise SystemExit(f"Refusing unexpected scheduler change: {address}")
            if without_path(before_schedule, schedule_path) != without_path(after_schedule, schedule_path):
                raise SystemExit(f"Refusing non-schedule changes to {address}")
            print(f"Allowed schedule update: {address}")
            continue
        if path is None or change["actions"] != ["update"]:
            raise SystemExit(f"Refusing unexpected resource change: {address}: {change['actions']}")
        try:
            before = without_path(change["before"], path)
            after = without_path(change["after"], path)
        except (KeyError, IndexError, TypeError):
            raise SystemExit(f"Unexpected resource structure: {address}") from None
        if before != after:
            raise SystemExit(f"Refusing non-image changes to {address}")
        print(f"Allowed image update: {address}")
    print("Plan contains only allowed image updates.")


if __name__ == "__main__":
    main()
