from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


User = get_user_model()


class SystemMetricsTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(
            username="admin",
            password="test-password",
        )

        cls.staff_user = User.objects.create_user(
            username="staff",
            password="test-password",
            is_staff=True,
        )

        cls.regular_user = User.objects.create_user(
            username="regular",
            password="test-password",
        )

    def setUp(self):
        self.url = reverse("system_metrics")

    @patch("admin_monitoring.views.get_metrics")
    def test_superuser_can_retrieve_metrics(self, mock_metrics):
        mock_metrics.return_value = {
            "cpu_usage": 12.5,
            "ram_usage": 32.0,
            "disk_usage": 45.0,
            "uptime_seconds": 86400,
        }

        self.client.force_login(self.superuser)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        data = response.json()

        self.assertEqual(data["cpu_usage"], 12.5)
        self.assertEqual(data["ram_usage"], 32.0)
        self.assertEqual(data["disk_usage"], 45.0)
        self.assertEqual(data["uptime_seconds"], 86400)
        self.assertIn("timestamp", data)

        mock_metrics.assert_called_once_with(
            cpu_interval=0.25
        )

    @patch("admin_monitoring.views.get_metrics")
    def test_anonymous_user_is_denied(self, mock_metrics):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)
        mock_metrics.assert_not_called()

    @patch("admin_monitoring.views.get_metrics")
    def test_regular_user_is_denied(self, mock_metrics):
        self.client.force_login(self.regular_user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)
        mock_metrics.assert_not_called()

    @patch("admin_monitoring.views.get_metrics")
    def test_staff_user_is_denied(self, mock_metrics):
        self.client.force_login(self.staff_user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)
        mock_metrics.assert_not_called()

    @patch("admin_monitoring.views.get_metrics")
    def test_post_request_is_rejected(self, mock_metrics):
        self.client.force_login(self.superuser)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 405)
        mock_metrics.assert_not_called()

    @patch("admin_monitoring.views.get_metrics")
    def test_collection_failure(self, mock_metrics):
        mock_metrics.side_effect = OSError(
            "Simulated collection failure"
        )

        self.client.force_login(self.superuser)

        with self.assertLogs("admin_monitoring.views", level="ERROR"):
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 503)

    @patch("admin_monitoring.views.get_metrics")
    def test_metrics_are_not_cached(self, mock_metrics):
        mock_metrics.return_value = {
            "cpu_usage": 10.0,
            "ram_usage": 20.0,
            "disk_usage": 30.0,
            "uptime_seconds": 3600,
        }

        self.client.force_login(self.superuser)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])