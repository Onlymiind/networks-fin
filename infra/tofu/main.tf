provider "incus" {
  default_remote = var.incus_remote
}

locals {
  nodes = toset(["control", "worker1", "worker2"])
}

resource "incus_project" "lab" {
  name        = var.incus_project
  description = "Three-node K3s networking lab managed by OpenTofu"
  config = {
    "features.images"   = "false"
    "features.profiles" = "true"
    "features.networks" = "false"
  }
}

resource "incus_network" "cluster" {
  name = "netlab0"
  type = "bridge"
  config = {
    "bridge.mtu"       = tostring(var.network_mtu)
    "ipv4.nat"         = "true"
    "ipv4.dhcp.expiry" = "infinite"
    "ipv6.address"     = "none"
    "dns.domain"       = "nodes.lab.test"
  }
}

resource "incus_storage_pool" "nodes" {
  name   = "networks-lab-root"
  driver = "dir"
}

resource "incus_instance" "node" {
  for_each  = local.nodes
  name      = "networks-${each.key}"
  project   = incus_project.lab.name
  image     = "images:ubuntu/24.04/cloud"
  type      = "virtual-machine"
  profiles  = []
  ephemeral = false
  running   = true

  config = {
    "boot.autostart"      = "false"
    "limits.cpu"          = tostring(var.cpus)
    "limits.memory"       = "${each.key == "control" ? var.control_memory_mb : var.memory_mb}MiB"
    "security.secureboot" = "false"
    "cloud-init.user-data" = "#cloud-config\n${yamlencode({
      hostname         = each.key
      manage_etc_hosts = true
      ssh_pwauth       = false
      disable_root     = true
      users = [{
        name = "ubuntu"
        # This image uses UsePAM=no: a locked account also blocks SSH keys.
        # An unusable password hash permits key authentication only.
        lock_passwd         = false
        hashed_passwd       = "*"
        groups              = ["sudo"]
        shell               = "/bin/bash"
        sudo                = ["ALL=(ALL) NOPASSWD:ALL"]
        ssh_authorized_keys = [trimspace(file(pathexpand(var.ssh_public_key_path)))]
      }]
      packages = ["openssh-server", "python3"]
      write_files = [{
        path    = "/etc/apt/apt.conf.d/99-networks-retries"
        content = "Acquire::Retries \"5\";\n"
      }]
    })}"
    "cloud-init.network-config" = yamlencode({
      version = 2
      ethernets = {
        lab = {
          match             = { driver = "virtio_net" }
          mtu               = var.network_mtu
          dhcp4             = true
          "dhcp-identifier" = "mac"
        }
      }
    })
  }

  device {
    name = "root"
    type = "disk"
    properties = {
      pool = incus_storage_pool.nodes.name
      path = "/"
      size = "32GiB"
    }
  }

  device {
    name = "eth0"
    type = "nic"
    properties = {
      network = incus_network.cluster.name
      name    = "eth0"
    }
  }

  wait_for {
    type = "cloud-init"
  }

  wait_for {
    type = "ipv4"
  }

  lifecycle {
    # Preserve the NIC identity and seed network config of existing VMs.
    ignore_changes = [config["cloud-init.network-config"], device]
  }
}

output "nodes" {
  value = { for name, instance in incus_instance.node : name => {
    name = instance.name
    ip   = instance.ipv4_address
  } }
}

output "control_address" {
  value = incus_instance.node["control"].ipv4_address
}

output "incus_connection" {
  value = {
    remote  = var.incus_remote
    project = var.incus_project
  }
}
