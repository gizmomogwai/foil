# frozen_string_literal: true

require "json"
require "open3"

def xcodebuild_command(*actions, destination:, code_signing_allowed:, extra_args: [])
  command = [
    "xcodebuild",
    "-project", "Foil.xcodeproj",
    "-scheme", "Foil",
    "-destination", destination,
    "CODE_SIGNING_ALLOWED=#{code_signing_allowed}",
  ]
  command.concat(extra_args)
  command.concat(actions)
end

def capture_command(*command)
  stdout, stderr, status = Open3.capture3(*command)
  return stdout if status.success?

  $stdout.print(stdout)
  $stderr.print(stderr)
  raise "Command failed"
end

def run_xcodebuild(
  *actions,
  destination: "generic/platform=watchOS",
  code_signing_allowed: "NO",
)
  sh(
    *xcodebuild_command(
      *actions,
      destination: destination,
      code_signing_allowed: code_signing_allowed
    )
  )
end

def build_settings(destination:, code_signing_allowed:)
  output = capture_command(
    *xcodebuild_command(
      destination: destination,
      code_signing_allowed: code_signing_allowed,
      extra_args: ["-showBuildSettings", "-json"]
    )
  )
  JSON.parse(output).fetch(0).fetch("buildSettings")
end

def built_app_info(destination:, code_signing_allowed:)
  settings = build_settings(
    destination: destination,
    code_signing_allowed: code_signing_allowed
  )

  {
    app_path: File.join(
      settings.fetch("TARGET_BUILD_DIR"),
      settings.fetch("WRAPPER_NAME")
    ),
    bundle_id: settings.fetch("PRODUCT_BUNDLE_IDENTIFIER"),
  }
end

def connected_watch_devices
  output = capture_command(
    "xcrun",
    "devicectl",
    "list",
    "devices",
    "--json-output",
    "-"
  )

  JSON.parse(output).fetch("result").fetch("devices").select do |device|
    device.dig("hardwareProperties", "platform") == "watchOS" &&
      device.dig("hardwareProperties", "reality") == "physical" &&
      device.dig("connectionProperties", "pairingState") == "paired"
  end
end

def watch_udid
  watches = connected_watch_devices
  raise "No paired Apple Watch found. Connect a watch in Xcode." if watches.empty?

  if watches.length > 1
    device_list = watches.map do |device|
      "#{device.dig('deviceProperties', 'name')} (#{device.dig('hardwareProperties', 'udid')})"
    end
    raise "Multiple connected Apple Watches found."
  end

  watches.first.dig("hardwareProperties", "udid")
end

desc "Build the Foil watchOS app for Apple Watch devices"
task :build do
  run_xcodebuild("build")
end

desc "Clean the Foil watchOS app build products"
task :clean do
  run_xcodebuild("clean")
end

desc "Build, install, and launch the Foil app on a connected Apple Watch"
task :run do
  udid = watch_udid
  destination = "id=#{udid}"
  app_info = nil

  run_xcodebuild(
    "build",
    destination: destination,
    code_signing_allowed: "YES",
  )
  app_info = built_app_info(
    destination: destination,
    code_signing_allowed: RUN_CODE_SIGNING_ALLOWED
  )

  raise "Built app not found at #{app_info[:app_path]}" unless File.directory?(app_info[:app_path])

  sh(
    "xcrun",
    "devicectl",
    "device",
    "install",
    "app",
    "--device",
    udid,
    app_info[:app_path]
  )

  launch_command = [
    "xcrun",
    "devicectl",
    "device",
    "process",
    "launch",
    "--device",
    udid,
    "--terminate-existing",
    app_info[:bundle_id],
  ]
  sh(*launch_command)
end

task default: :build
