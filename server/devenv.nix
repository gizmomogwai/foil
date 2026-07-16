{ pkgs, lib, config, inputs, ... }:

{
  languages.ruby = {
    enable = true;
    version = "4.0.7";
    bundler.enable = true;
  };

  languages.python = {
    enable = true;
    venv.enable = true;
    venv.requirements = ./requirements.txt;
  };

  processes.server.exec = "bundle exec ruby app.rb";
}
