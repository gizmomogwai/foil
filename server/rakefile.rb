desc "Run the server in podman"
task :default do
  sh "podman run --rm -it -v#{`pwd`.strip}:/ws -p 8080:8080 ruby:4.0.5 /bin/bash -c 'cd /ws && bundle install && ruby app.rb'"
end
