from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AccessLog
from apps.bookings.models import Appointment, AppointmentStatusChange
from apps.common.testing import make_appointment, make_bookable_provider, make_patient, make_user
from apps.patients.access import can_view_patient

S = Appointment.Status


def api_as(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class ActionTestCase(TestCase):
    def setUp(self):
        self.doctor_user, self.doctor = make_bookable_provider()
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        self.client = api_as(self.doctor_user)

    def appt(self, minutes_from_now=0, status=S.CONFIRMED, mode="video", length=30):
        """An appointment starting `minutes_from_now` minutes from now."""
        start = timezone.now() + timedelta(minutes=minutes_from_now)
        return make_appointment(
            self.patient, self.doctor, status=status, mode=mode,
            scheduled_start=start, scheduled_end=start + timedelta(minutes=length),
        )

    def act(self, appt, action, client=None):
        url_name = "appointment-" + action.replace("_", "-")  # DRF names routes with hyphens
        return (client or self.client).post(reverse(url_name, args=[appt.pk]))


class StartTests(ActionTestCase):
    def test_provider_can_start_when_it_is_time(self):
        appt = self.appt(minutes_from_now=5)
        res = self.act(appt, "start")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "in_progress")

    def test_can_start_a_little_early_but_not_too_early(self):
        self.assertEqual(self.act(self.appt(minutes_from_now=10), "start").status_code, 200)
        too_early = self.appt(minutes_from_now=120)
        res = self.act(too_early, "start")
        self.assertEqual(res.status_code, 400)
        self.assertIn("too early", res.data["detail"])

    def test_can_start_a_little_late_but_not_after_the_time_has_passed(self):
        self.assertEqual(self.act(self.appt(minutes_from_now=-40), "start").status_code, 200)  # ended 10 min ago
        gone = self.appt(minutes_from_now=-200)
        res = self.act(gone, "start")
        self.assertEqual(res.status_code, 400)
        self.assertIn("passed", res.data["detail"])

    def test_a_home_visit_can_be_started_after_setting_off(self):
        appt = self.appt(minutes_from_now=0, status=S.EN_ROUTE, mode="home")
        self.assertEqual(self.act(appt, "start").status_code, 200)

    def test_cannot_start_twice(self):
        appt = self.appt(minutes_from_now=0)
        self.act(appt, "start")
        self.assertEqual(self.act(appt, "start").status_code, 400)


class EnRouteTests(ActionTestCase):
    def test_home_visit_can_be_marked_on_the_way(self):
        appt = self.appt(minutes_from_now=60, mode="home")
        res = self.act(appt, "en_route")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "en_route")

    def test_video_consultations_cannot_be_marked_on_the_way(self):
        res = self.act(self.appt(minutes_from_now=60, mode="video"), "en_route")
        self.assertEqual(res.status_code, 400)

    def test_too_early_to_set_off_is_refused(self):
        self.assertEqual(self.act(self.appt(minutes_from_now=600, mode="home"), "en_route").status_code, 400)

    def test_only_a_confirmed_appointment_can_be_marked(self):
        appt = self.appt(minutes_from_now=60, mode="home", status=S.IN_PROGRESS)
        self.assertEqual(self.act(appt, "en_route").status_code, 400)


class CompleteTests(ActionTestCase):
    def test_an_appointment_in_progress_can_be_completed(self):
        appt = self.appt(status=S.IN_PROGRESS)
        res = self.act(appt, "complete")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "completed")

    def test_cannot_complete_something_that_has_not_started(self):
        self.assertEqual(self.act(self.appt(status=S.CONFIRMED), "complete").status_code, 400)

    def test_the_doctor_still_sees_the_patient_after_completion(self):
        appt = self.appt(status=S.IN_PROGRESS)
        self.act(appt, "complete")
        self.assertTrue(can_view_patient(self.doctor_user, self.patient))


class NoShowTests(ActionTestCase):
    def test_can_report_a_no_show_after_the_grace_period(self):
        appt = self.appt(minutes_from_now=-20)
        res = self.act(appt, "no_show")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "no_show")

    def test_cannot_report_a_no_show_before_the_grace_period_ends(self):
        res = self.act(self.appt(minutes_from_now=-5), "no_show")
        self.assertEqual(res.status_code, 400)
        self.assertIn("more time", res.data["detail"])

    def test_a_home_visit_where_the_patient_was_not_in_can_be_a_no_show(self):
        appt = self.appt(minutes_from_now=-20, status=S.EN_ROUTE, mode="home")
        self.assertEqual(self.act(appt, "no_show").status_code, 200)

    def test_cannot_report_a_no_show_once_the_appointment_has_started(self):
        appt = self.appt(minutes_from_now=-20, status=S.IN_PROGRESS)
        self.assertEqual(self.act(appt, "no_show").status_code, 400)


class WhoCanActTests(ActionTestCase):
    def setUp(self):
        super().setUp()
        self.appt_now = self.appt(minutes_from_now=0)

    def test_the_patient_cannot_run_provider_actions(self):
        for action in ("start", "complete", "no_show", "en_route"):
            with self.subTest(action=action):
                self.assertEqual(self.act(self.appt_now, action, client=api_as(self.account)).status_code, 403)
        self.appt_now.refresh_from_db()
        self.assertEqual(self.appt_now.status, S.CONFIRMED)

    def test_another_doctor_cannot_see_or_act_on_it(self):
        other_user, _ = make_bookable_provider()
        self.assertEqual(self.act(self.appt_now, "start", client=api_as(other_user)).status_code, 404)

    def test_an_unverified_or_suspended_provider_cannot_act(self):
        self.doctor.suspend(by=make_user(role=User.Role.ADMIN))
        self.assertEqual(self.act(self.appt_now, "start").status_code, 404)

    def test_support_and_admin_cannot_act(self):
        for role in (User.Role.SUPPORT, User.Role.ADMIN):
            self.assertEqual(self.act(self.appt_now, "start", client=api_as(make_user(role=role))).status_code, 404)

    def test_login_is_required(self):
        self.assertEqual(self.act(self.appt_now, "start", client=APIClient()).status_code, 401)

    def test_a_request_that_is_not_yet_paid_is_invisible_to_the_provider(self):
        unpaid = self.appt(minutes_from_now=0, status=S.REQUESTED)
        self.assertEqual(self.act(unpaid, "start").status_code, 404)


class RecordKeepingTests(ActionTestCase):
    def test_each_action_is_in_the_status_history_with_the_provider_named(self):
        appt = self.appt(minutes_from_now=0)
        self.act(appt, "start")
        self.act(appt, "complete")
        changes = list(AppointmentStatusChange.objects.values_list("from_status", "to_status", "changed_by"))
        self.assertEqual(
            changes,
            [("confirmed", "in_progress", self.doctor_user.pk), ("in_progress", "completed", self.doctor_user.pk)],
        )

    def test_each_action_is_audit_logged(self):
        appt = self.appt(minutes_from_now=0)
        self.act(appt, "start")
        log = AccessLog.objects.get()
        self.assertEqual(
            (log.user, log.patient, log.action, log.object_type),
            (self.doctor_user, self.patient, "start", "Appointment"),
        )

    def test_a_refused_action_leaves_no_trace(self):
        appt = self.appt(minutes_from_now=600)
        self.act(appt, "start")
        self.assertEqual(AccessLog.objects.count(), 0)
        self.assertEqual(AppointmentStatusChange.objects.count(), 0)

    def test_the_patient_sees_the_new_status(self):
        appt = self.appt(minutes_from_now=0)
        self.act(appt, "start")
        res = api_as(self.account).get(reverse("appointment-detail", args=[appt.pk]))
        self.assertEqual(res.data["status"], "in_progress")


class TransitionTableTests(TestCase):
    def test_a_provider_who_arrives_to_an_empty_house_can_report_a_no_show(self):
        self.assertIn(S.NO_SHOW, Appointment.TRANSITIONS[S.EN_ROUTE])