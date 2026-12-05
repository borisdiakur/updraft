import json


def load_settings(settings, settings_file_path):
    if not settings_file_path.exists():
        print(
            "[Updraft] No settings file found; using defaults"
        )
        return "Using default settings."

    try:
        with settings_file_path.open(
            mode="r",
            encoding="utf-8",
        ) as settings_file:
            data = json.load(settings_file)

        settings.load_from_dict(data)

        print(
            "[Updraft] Settings loaded from "
            f"{settings_file_path}"
        )

        return "Settings loaded."

    except (
        OSError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
    ) as error:
        settings.reset_to_defaults()
        settings.validate()

        print(
            "[Updraft] Failed to load settings: "
            f"{error}"
        )

        return "Settings could not be loaded; using defaults."


def save_settings(settings, settings_file_path):
    settings.validate()

    try:
        with settings_file_path.open(
            mode="w",
            encoding="utf-8",
        ) as settings_file:
            json.dump(
                settings.to_dict(),
                settings_file,
                indent=2,
                sort_keys=True,
            )

        print(
            "[Updraft] Settings saved to "
            f"{settings_file_path}"
        )

        return "Settings saved."

    except OSError as error:
        print(
            "[Updraft] Failed to save settings: "
            f"{error}"
        )

        return "Could not save settings."