# Setup Linux or macOS machine for Software Development

## One-Time Setup

```
make conda-env
```

## Start Environment

```
make shell
cd {fedora|mac}
sudo ./setup-all
```

## Public examples and test records

Use machine roles such as *build host*, *agent host*, and *desktop* in
documentation, filenames, test fixtures, and commit messages. Keep real
hostnames and SSH destinations in local configuration. The examples use
`image-source` as the SSH alias for an image build host.
