variable "incus_remote" {
  description = "An authenticated Incus remote configured with the Incus CLI."
  type        = string
  default     = "local"
}

variable "incus_project" {
  type    = string
  default = "networks-lab"
}

variable "ssh_public_key_path" {
  type    = string
  default = "~/.ssh/networks-lab.pub"
}

variable "memory_mb" {
  description = "RAM in MiB for each worker VM."
  type        = number
  default     = 1536
  validation {
    condition     = var.memory_mb >= 1536 && floor(var.memory_mb) == var.memory_mb
    error_message = "memory_mb must be an integer of at least 1536 MiB."
  }
}

variable "control_memory_mb" {
  description = "RAM in MiB for the control VM, which also runs monitoring."
  type        = number
  default     = 3072
  validation {
    condition     = var.control_memory_mb >= 2048 && floor(var.control_memory_mb) == var.control_memory_mb
    error_message = "control_memory_mb must be an integer of at least 2048 MiB."
  }
}

variable "cpus" {
  type    = number
  default = 2
}

variable "network_mtu" {
  description = "MTU for the bridge and VM NICs; must not exceed the host's outbound MTU."
  type        = number
  default     = 1376
  validation {
    condition     = var.network_mtu >= 1280 && var.network_mtu <= 1500 && floor(var.network_mtu) == var.network_mtu
    error_message = "network_mtu must be an integer between 1280 and 1500."
  }
}
