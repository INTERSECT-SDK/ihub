"""Load jupyterhub_config.py the way JupyterHub does and check the spawner setup.

Run inside the hub image, which has JupyterHub and both spawners installed:

    docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
      -v "$PWD/apps/backend/jupyter_hub:/src:ro" -w /src --entrypoint python3 \
      ghcr.io/intersect-sdk/ihub-jupyterhub:<tag> -m unittest discover -s tests -v
"""

import importlib
import os
import unittest
from pathlib import Path
from unittest import mock

from traitlets.config import Config, PyFileConfigLoader

CONFIG_DIR = Path(__file__).resolve().parents[1]

# Settings every deployment provides; dev_bypass avoids the OAuth settings.
BASE_ENV = {
    "JH_ADMIN_TOKEN": "test-token",
    "AUTH_MODE": "dev_bypass",
    "ENVIRONMENT": "development",
}
DOCKER_ENV = {
    "DOCKER_NOTEBOOK_IMAGE": "quay.io/jupyterhub/singleuser:5.4.2",
    "DOCKER_NETWORK_NAME": "ihub-network",
}
KUBERNETES_ENV = {
    "JUPYTERHUB_SPAWNER": "kubernetes",
    "KUBESPAWNER_IMAGE": "quay.io/jupyterhub/singleuser:5.4.2",
}


def load_config(env: dict[str, str]) -> Config:
    """Load the hub config with only BASE_ENV and ``env`` set."""
    with mock.patch.dict(os.environ, {**BASE_ENV, **env}, clear=True):
        return PyFileConfigLoader("jupyterhub_config.py", path=str(CONFIG_DIR)).load_config()


class SpawnerConfigTests(unittest.TestCase):
    def test_hub_image_ships_both_spawners(self) -> None:
        for module in ("dockerspawner", "kubespawner"):
            with self.subTest(module=module):
                importlib.import_module(module)

    def test_docker_is_the_default_spawner(self) -> None:
        config = load_config(DOCKER_ENV)

        self.assertEqual(config.JupyterHub.spawner_class, "dockerspawner.DockerSpawner")
        self.assertEqual(config.DockerSpawner.image, DOCKER_ENV["DOCKER_NOTEBOOK_IMAGE"])
        self.assertEqual(config.DockerSpawner.network_name, "ihub-network")
        self.assertEqual(
            config.DockerSpawner.volumes["ihub-services_ihub_projects"],
            "/home/{username}/projects",
        )
        # The notebook image ships its server config; no shared config volume.
        self.assertNotIn(
            "ihub-services_ihub_jupyter_single_user_config", config.DockerSpawner.volumes
        )

    def test_kubernetes_spawner_needs_no_docker_settings(self) -> None:
        config = load_config(KUBERNETES_ENV)

        self.assertEqual(config.JupyterHub.spawner_class, "kubespawner.KubeSpawner")
        self.assertNotIn("DockerSpawner", config)
        self.assertEqual(config.KubeSpawner.image, KUBERNETES_ENV["KUBESPAWNER_IMAGE"])

    def test_kubernetes_gives_each_user_a_writable_rwo_volume(self) -> None:
        spawner = load_config(KUBERNETES_ENV).KubeSpawner

        self.assertTrue(spawner.storage_pvc_ensure)
        self.assertEqual(spawner.storage_access_modes, ["ReadWriteOnce"])
        self.assertEqual(spawner.storage_capacity, "10Gi")
        self.assertNotIn("storage_class", spawner)  # cluster default class
        # The singleuser image runs as uid 1000, gid 100.
        self.assertEqual(spawner.fs_gid, 100)
        self.assertEqual(
            spawner.volumes,
            [{"name": "home", "persistentVolumeClaim": {"claimName": "claim-{user_server}"}}],
        )
        self.assertEqual(spawner.volume_mounts, [{"name": "home", "mountPath": "/home/jovyan"}])

    def test_kubernetes_storage_from_env(self) -> None:
        spawner = load_config(
            {
                **KUBERNETES_ENV,
                "KUBESPAWNER_STORAGE_CLASS": "cinder-csi",
                "KUBESPAWNER_STORAGE_CAPACITY": "20Gi",
            }
        ).KubeSpawner

        self.assertEqual(spawner.storage_class, "cinder-csi")
        self.assertEqual(spawner.storage_capacity, "20Gi")

    def test_notebook_servers_get_the_sync_api_url_when_set(self) -> None:
        for env in (DOCKER_ENV, KUBERNETES_ENV):
            with self.subTest(spawner=env.get("JUPYTERHUB_SPAWNER", "docker")):
                synced = load_config({**env, "IHUB_API_URL": "http://ihub-server:8000"})
                unsynced = load_config(env)

                self.assertEqual(
                    synced.Spawner.environment["IHUB_API_URL"], "http://ihub-server:8000"
                )
                self.assertNotIn("IHUB_API_URL", unsynced.Spawner.environment)

    def test_unknown_spawner_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "JUPYTERHUB_SPAWNER.*swarm"):
            load_config({"JUPYTERHUB_SPAWNER": "swarm"})


if __name__ == "__main__":
    unittest.main()
