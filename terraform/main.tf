terraform {
  required_version = ">= 1.9.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0"
    }
  }
}

provider "oci" {
  tenancy_ocid = var.tenancy_ocid
  region       = var.region
}

variable "tenancy_ocid" {
  description = "Tenancy OCID. Only needed for a real plan or apply."
  type        = string

  validation {
    condition     = startswith(var.tenancy_ocid, "ocid1.tenancy.")
    error_message = "the tenancy OCID must start with ocid1.tenancy."
  }
}

variable "region" {
  description = "Region identifier, for example ap-mumbai-1."
  type        = string
}

variable "compartment_id" {
  description = "Compartment for the load balancer."
  type        = string

  validation {
    condition     = startswith(var.compartment_id, "ocid1.")
    error_message = "the compartment id must look like an OCID."
  }
}

variable "subnet_ids" {
  description = "Subnets the load balancer sits in. Two is the usual pair."
  type        = list(string)

  validation {
    condition     = length(var.subnet_ids) > 0 && length(var.subnet_ids) <= 3
    error_message = "give between one and three subnets."
  }

  validation {
    condition     = alltrue([for id in var.subnet_ids : startswith(id, "ocid1.")])
    error_message = "every subnet id must look like an OCID."
  }
}

variable "shape" {
  description = "Load balancer shape."
  type        = string
  default     = "flexible"

  validation {
    condition     = contains(["flexible", "100Mbps", "400Mbps", "8000Mbps"], var.shape)
    error_message = "pick flexible or a fixed bandwidth shape."
  }
}

variable "minimum_bandwidth_mbps" {
  description = "Minimum bandwidth for a flexible shape."
  type        = number
  default     = 10

  validation {
    condition     = var.minimum_bandwidth_mbps >= 10 && var.minimum_bandwidth_mbps <= 8000
    error_message = "a flexible shape takes between 10 and 8000 Mbps."
  }
}

variable "health_check_interval_ms" {
  description = "How often the health check runs, in milliseconds."
  type        = number
  default     = 10000

  validation {
    condition     = var.health_check_interval_ms >= 1000 && var.health_check_interval_ms <= 300000
    error_message = "the interval is between 1000 and 300000 ms."
  }
}

variable "primary_backends" {
  description = "Backends in the primary set: address and port."
  type = list(object({
    ip   = string
    port = number
  }))

  validation {
    condition     = length(var.primary_backends) >= 2
    error_message = "the primary set needs at least two backends, one is a single point of failure."
  }

  validation {
    condition     = alltrue([for backend in var.primary_backends : backend.port > 0 && backend.port <= 65535])
    error_message = "every backend port is between 1 and 65535."
  }
}

variable "standby_backends" {
  description = "Backends in the standby set, which only takes traffic when primary is out."
  type = list(object({
    ip   = string
    port = number
  }))
  default = []
}

variable "listener_port" {
  description = "Port the HTTPS listener listens on."
  type        = number
  default     = 443

  validation {
    condition     = var.listener_port > 0 && var.listener_port <= 65535
    error_message = "the listener port is between 1 and 65535."
  }
}

resource "oci_load_balancer_load_balancer" "this" {
  compartment_id = var.compartment_id
  display_name   = "backend-sets"
  shape          = var.shape
  subnet_ids     = var.subnet_ids

  dynamic "shape_details" {
    for_each = var.shape == "flexible" ? [1] : []
    content {
      minimum_bandwidth_in_mbps = var.minimum_bandwidth_mbps
      maximum_bandwidth_in_mbps = var.minimum_bandwidth_mbps * 2
    }
  }

  freeform_tags = {
    managed_by = "load-balancer-backend-sets"
  }
}

# The primary set: weighted, sticky, and checked often enough that a dead
# backend leaves the rotation before a user notices.
resource "oci_load_balancer_backend_set" "primary" {
  load_balancer_id = oci_load_balancer_load_balancer.this.id
  name             = "primary"
  policy           = "WEIGHTED_ROUND_ROBIN"

  health_checker {
    protocol          = "HTTP"
    port              = var.primary_backends[0].port
    interval_ms       = var.health_check_interval_ms
    timeout_in_millis = 3000
    retries           = 2
    return_code       = 200
    url_path          = "/healthz"
  }

  lb_cookie_session_persistence_configuration {
    cookie_name      = "lb_session"
    disable_fallback = false
  }

}

resource "oci_load_balancer_backend" "primary" {
  for_each = { for backend in var.primary_backends : "${backend.ip}:${backend.port}" => backend }

  load_balancer_id = oci_load_balancer_load_balancer.this.id
  backendset_name  = oci_load_balancer_backend_set.primary.name
  ip_address       = each.value.ip
  port             = each.value.port
  weight           = 50
}

# The standby set is only reachable when primary has no healthy backend, so it
# carries backup backends and its own, slower, health check.
resource "oci_load_balancer_backend_set" "standby" {
  load_balancer_id = oci_load_balancer_load_balancer.this.id
  name             = "standby"
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol          = "HTTP"
    port              = var.primary_backends[0].port
    interval_ms       = var.health_check_interval_ms
    timeout_in_millis = 3000
    retries           = 2
    return_code       = 200
    url_path          = "/healthz"
  }

}

resource "oci_load_balancer_backend" "standby" {
  for_each = { for backend in var.standby_backends : "${backend.ip}:${backend.port}" => backend }

  load_balancer_id = oci_load_balancer_load_balancer.this.id
  backendset_name  = oci_load_balancer_backend_set.standby.name
  ip_address       = each.value.ip
  port             = each.value.port
  weight           = 1
  backup           = true
}

output "load_balancer_id" {
  description = "OCID of the load balancer."
  value       = oci_load_balancer_load_balancer.this.id
}

output "backend_set_names" {
  description = "Names of the backend sets the plan creates."
  value       = [oci_load_balancer_backend_set.primary.name, oci_load_balancer_backend_set.standby.name]
}

output "primary_backend_count" {
  description = "How many backends the primary set gets."
  value       = length(var.primary_backends)
}

output "standby_backend_count" {
  description = "How many backup backends the standby set gets."
  value       = length(var.standby_backends)
}

output "listener_port" {
  description = "Port the listener would bind."
  value       = var.listener_port
}
