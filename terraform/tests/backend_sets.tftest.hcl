# The provider is mocked, so the plan runs without credentials or a tenancy.
mock_provider "oci" {}

variables {
  tenancy_ocid   = "ocid1.tenancy.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  region         = "ap-mumbai-1"
  compartment_id = "ocid1.compartment.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  subnet_ids     = ["ocid1.subnet.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]
  primary_backends = [
    { ip = "10.0.10.11", port = 8080 },
    { ip = "10.0.10.12", port = 8080 },
  ]
}

run "plans_two_sets_and_two_primary_backends" {
  command = plan

  assert {
    condition     = output.primary_backend_count == 2
    error_message = "both primary backends are planned."
  }

  assert {
    condition     = output.standby_backend_count == 0
    error_message = "no standby backends were given, so none are planned."
  }

  assert {
    condition     = length(output.backend_set_names) == 2
    error_message = "the plan creates the primary and standby sets."
  }

  assert {
    condition     = oci_load_balancer_backend_set.primary.policy == "WEIGHTED_ROUND_ROBIN"
    error_message = "the primary set is weighted so canary weights work."
  }
}

run "a_standby_backend_is_marked_backup" {
  command = plan

  variables {
    standby_backends = [{ ip = "10.0.10.21", port = 8080 }]
  }

  assert {
    condition     = output.standby_backend_count == 1
    error_message = "one standby backend means one resource."
  }

  assert {
    condition     = oci_load_balancer_backend.standby["10.0.10.21:8080"].backup == true
    error_message = "standby backends only take traffic when primary is out."
  }
}

run "rejects_a_single_primary_backend" {
  command = plan

  variables {
    primary_backends = [{ ip = "10.0.10.11", port = 8080 }]
  }

  expect_failures = [var.primary_backends]
}

run "rejects_a_backend_port_of_zero" {
  command = plan

  variables {
    primary_backends = [
      { ip = "10.0.10.11", port = 0 },
      { ip = "10.0.10.12", port = 8080 },
    ]
  }

  expect_failures = [var.primary_backends]
}

run "rejects_an_unknown_shape" {
  command = plan

  variables {
    shape = "huge"
  }

  expect_failures = [var.shape]
}

run "rejects_bandwidth_below_the_floor" {
  command = plan

  variables {
    minimum_bandwidth_mbps = 5
  }

  expect_failures = [var.minimum_bandwidth_mbps]
}

run "rejects_a_slow_health_interval" {
  command = plan

  variables {
    health_check_interval_ms = 600000
  }

  expect_failures = [var.health_check_interval_ms]
}

run "rejects_a_bad_listener_port" {
  command = plan

  variables {
    listener_port = 0
  }

  expect_failures = [var.listener_port]
}

run "rejects_a_subnet_that_is_not_an_ocid" {
  command = plan

  variables {
    subnet_ids = ["subnet-1"]
  }

  expect_failures = [var.subnet_ids]
}

run "rejects_four_subnets" {
  command = plan

  variables {
    subnet_ids = [
      "ocid1.subnet.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "ocid1.subnet.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaab",
      "ocid1.subnet.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaac",
      "ocid1.subnet.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaad",
    ]
  }

  expect_failures = [var.subnet_ids]
}
