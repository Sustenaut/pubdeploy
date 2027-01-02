Feature: Which images are built again for security, and which of the new ones are kept
  k8s-patch.yml looks every night at what each unit runs and at the versions kept for going
  back. It builds again what has a hole with a fix, and keeps the new image only when the
  service's own packages are the same and something was fixed.

  Scenario: The last five versions that ran are looked at, and the last of each of the past 7 days
    Given the deploys of "app", newest first
      | commit | day        | ended   |
      | a1     | 2027-01-02 | success |
      | a2     | 2027-01-02 | failure |
      | a3     | 2027-01-02 | success |
      | a4     | 2027-01-02 | success |
      | a5     | 2027-01-02 | success |
      | a6     | 2027-01-02 | success |
      | a7     | 2027-01-02 | success |
      | b1     | 2026-12-30 | success |
      | b2     | 2026-12-30 | success |
      | c1     | 2026-12-25 | success |
    When I plan the patching of "app"
    Then the versions are "a1, a3, a4, a5, a6, b1"
    And those that run are "a1"

  Scenario: A service deployed seldom still has five
    Given the deploys of "app", newest first
      | commit | day        | ended   |
      | a1     | 2026-12-01 | success |
      | a1     | 2026-11-30 | success |
      | a2     | 2026-11-20 | success |
      | a3     | 2026-11-19 | success |
      | a4     | 2026-11-18 | success |
      | a5     | 2026-11-17 | success |
      | a6     | 2026-11-16 | success |
    When I plan the patching of "app"
    Then the versions are "a1, a2, a3, a4, a5"

  Scenario: After a deploy that failed nobody knows what runs, and the kept versions are still looked at
    Given the deploys of "app", newest first
      | commit | day        | ended   |
      | a1     | 2027-01-02 | failure |
      | a2     | 2027-01-01 | success |
    When I plan the patching of "app"
    Then the versions are "a2"
    And those that run are "none"
    And it says "app's newest deploy is failure, so what it runs is not known"

  Scenario: A deploy that never reached the server changed nothing about what runs
    Given the deploys of "app", newest first
      | commit | day        | ended    |
      | a1     | 2027-01-02 | inactive |
      | a2     | 2027-01-01 | success  |
    When I plan the patching of "app"
    Then the versions are "a2"
    And those that run are "a2"

  Scenario: A version kept for an earlier day is looked at by the digest deployed last
    Given the deploys of "app", newest first
      | commit | day        | ended   | digest |
      | a1     | 2027-01-02 | success | 1      |
      | a2     | 2027-01-02 | success | 2      |
      | a3     | 2027-01-02 | success | 3      |
      | a4     | 2027-01-02 | success | 4      |
      | a5     | 2027-01-02 | success | 5      |
      | a6     | 2027-01-02 | success | new    |
      | a6     | 2026-12-30 | success | old    |
    When I plan the patching of "app"
    Then the versions are "a1, a2, a3, a4, a5, a6"
    And "a6" is looked at by its digest "new", and runs as ""

  Scenario: Units that share an image are looked at once, by the digest deployed last
    Given the deploys of "app", newest first
      | commit | day        | ended   | digest |
      | a1     | 2027-01-01 | success | old    |
    And the deploys of "other", newest first
      | commit | day        | ended   | digest |
      | a1     | 2027-01-02 | success | new    |
    When I plan the patching of "app, other"
    Then the versions are "a1"
    And "a1" is looked at by its digest "new", and runs as "app other"

  Scenario: Nothing from before go_back, or from another branch, is looked at
    Given the deploys of "app", newest first
      | commit | day        | ended   |
      | a1     | 2027-01-02 | success |
      | a2     | 2027-01-02 | success |
      | a3     | 2027-01-02 | success |
    And "a2" is not on the default branch
    And nobody goes back to before "a1", which "a3" is
    When I plan the patching of "app"
    Then the versions are "a1"
    And it says "a2 is not a commit of main: it is left out"
    And it says "a3 is from before a1, and nobody goes back to it: it is left out"

  Scenario: A unit that was never deployed has nothing to look at
    Given the deploys of "app", newest first
      | commit | day | ended |
    When I plan the patching of "app"
    Then the versions are "none"
    And it says "app has no deploy on record: nothing of it is looked at"

  Scenario Outline: An image is built again only for a fix it can have: <why>
    Given an image with the hole "<hole>", fixed in "<fixed>"
    When I judge it against a base with "<base>"
    Then the reasons are "<reasons>"

    Examples:
      | why                                      | hole           | fixed     | base                  | reasons                           |
      | its own release has the fix              | openssl        | Debian:13 | PYTHON_VERSION=3.14.2 | openssl: 1 hole with a fix        |
      | only another release has the fix         | openssl        | Debian:14 | PYTHON_VERSION=3.14.2 | none                              |
      | the fix is one for our own package       | idna           | PyPI      | PYTHON_VERSION=3.14.2 | none                              |
      | the base has a newer Python              | none           | none      | PYTHON_VERSION=3.14.3 | Python 3.14.2: 3.14.3 is in the base |
      | the base has an older Python             | none           | none      | PYTHON_VERSION=3.14.1 | none                              |
      | what it starts from can't be told        | none           | none      | nothing               | none                              |

  Scenario Outline: What the scan saw is said, so that a night with nothing to fix can be checked: <why>
    Given an image with the hole "<hole>", fixed in "<fixed>"
    When I run pubdeploy on it
    Then it succeeds
    And stderr mentions "system packages: 1, holes with a fix: <with>, without one: <without>"

    Examples:
      | why                              | hole    | fixed     | with | without |
      | a hole with a fix                | openssl | Debian:13 | 1    | 0       |
      | only another release has the fix | openssl | Debian:14 | 0    | 1       |
      | no hole                          | none    | none      | 0    | 0       |

  Scenario Outline: The new image takes the old one's place when something is fixed: <why>
    Given an image with the hole "openssl", fixed in "Debian:13"
    And it built again, where <change>
    When I compare the two
    Then it succeeds
    And it prints "<says>"

    Examples:
      | why                        | change                          | says                    |
      | the hole is gone           | nothing is left to fix          | 1 of 1 holes fixed      |
      | the base's pip moved       | pip is 27.0                     | 1 of 1 holes fixed      |
      | the system's package moved | six is 1.17                     | 1 of 1 holes fixed      |
      | Python's patch moved       | Python is 3.14.3                | Python 3.14.2 to 3.14.3 |

  Scenario Outline: The new image is refused when it is a version nobody tested: <why>
    Given an image with the hole "openssl", fixed in "Debian:13"
    And it built again, where <change>
    When I compare the two
    Then the exit code is 1
    And stderr mentions "<says>: nobody tested this version so"

    Examples:
      | why                        | change                  | says                                        |
      | a package of ours moved | idna is 3.8      | the new image now has idna 3.8      |
      | the old one is missing  | idna is 3.8      | the new image no longer has idna 3.7 |
      | Python's minor moved    | Python is 3.15.0 | Python went from 3.14.2 to 3.15.0   |
      | Python went back        | Python is 3.14.1 | Python went from 3.14.2 to 3.14.1   |
      | the system's release moved | the system is Debian:14 | the system went from Debian:13 to Debian:14 |

  Scenario: The old image stays, and nothing is wrong, when today's base has no fix yet
    Given an image with the hole "openssl", fixed in "Debian:13"
    And it built again, where the hole is still there
    When I compare the two
    Then the exit code is 3
    And it prints "0 of 1 holes fixed"
    And it prints "still with a fix: openssl (since 2026-11-01)"

  Scenario: A fix is known since the system's own advisory, not since the hole was found
    Given an image with the hole "openssl", fixed in "Debian:13"
    And the system announced that fix on "2026-12-20"
    And it built again, where the hole is still there
    When I compare the two
    Then it prints "still with a fix: openssl (since 2026-12-20)"

  Scenario: What is no scan of an image is refused, never taken for one with nothing to fix
    Given a scan that lists nothing
    When I run pubdeploy on it
    Then the exit code is 2
    And stderr mentions "lists no package of the system"

  Scenario Outline: The image a Dockerfile's last stage starts from: <why>
    Given the Dockerfile "<text>"
    When I ask for its base
    Then it prints only "<base>"

    Examples:
      | why                       | text                                                                | base             |
      | the last of two           | FROM node:22-slim AS web; RUN true; FROM python:3.14-slim           | python:3.14-slim |
      | through an earlier stage  | FROM --platform=linux/amd64 node:22 AS Base; FROM base AS app       | node:22          |
      | an argument names it      | ARG V=1; FROM python:$V                                             |                  |
      | nothing                   | FROM golang:1 AS build; FROM scratch                                |                  |

  Scenario: A commit is checked as its own workflow says, unless an expression is in it
    Given a commit whose deploy workflow checks "ghcr.io/example/app" with "docker run old"
    When I ask what it gave for "ghcr.io/example/app"
    Then it prints "docker run old"
    When I ask what it gave for "ghcr.io/example/other"
    Then it prints only "null"
    Given a commit whose deploy workflow checks "ghcr.io/example/app" with "docker run ${{ vars.X }}"
    When I ask what it gave for "ghcr.io/example/app"
    Then it prints only "null"

  Scenario: The scanner is named by its version and digest
    When I ask for the scanner
    Then it prints "ghcr.io/google/osv-scanner:v"
    And it prints "@sha256:"

  Scenario Outline: k8s-patch runs only as patch.yml on the default branch, by its schedule or by hand
    When "<file>" on "<branch>" calls k8s-patch.yml on "<event>"
    Then it <ends>

    Examples:
      | file      | branch | event             | ends     |
      | patch.yml | main   | schedule          | succeeds |
      | patch.yml | main   | workflow_dispatch | succeeds |
      | patch.yml | main   | push              | fails    |
      | patch.yml | other  | workflow_dispatch | fails    |
      | other.yml | main   | schedule          | fails    |

  Scenario: An image an earlier night built is looked at in place of the one deployed
    Given run 7 of "patch.yml" on "main", by "schedule", kept "sha256:old" on "2027-01-01"
    And run 8 of "patch.yml" on "main", by "workflow_dispatch", kept "sha256:new" on "2027-01-02"
    When k8s-patch.yml asks which image of the commit to look at
    Then it succeeds
    And it looks at "sha256:new"

  Scenario Outline: The image that was deployed is looked at: <why>
    Given run 7 of "<file>" on "<branch>", by "<event>", kept "sha256:new" on "<day>"<but>
    When k8s-patch.yml asks which image of the commit to look at
    Then it succeeds
    And it looks at the one that was deployed

    Examples:
      | why                                  | file      | branch | event    | day        | but                           |
      | another workflow kept the other      | other.yml | main   | schedule | 2027-01-02 |                               |
      | another branch's run did             | patch.yml | other  | schedule | 2027-01-02 |                               |
      | it was started by a push             | patch.yml | main   | push     | 2027-01-02 |                               |
      | a fork's run did                     | patch.yml | main   | schedule | 2027-01-02 | , in a fork                   |
      | the commit was deployed again since  | patch.yml | main   | schedule | 2026-12-30 |                               |
      | what the run kept has expired        | patch.yml | main   | schedule | 2027-01-02 | , which expired               |
      | the registry no longer has it        | patch.yml | main   | schedule | 2027-01-02 | , which the registry has lost |

  Scenario: Nothing is pushed before the image is checked and compared, and the commit's tag is never
    When I read k8s-patch.yml
    Then it builds without the cache, checks, compares, pushes under a tag of its own and keeps the digest, in that order
    And only the two steps that push have anything to do after the comparison kept it
    And a version that runs nowhere does not fail the run
    And it may write nothing but packages
    And only its last job may start a workflow, after every version and also when one failed

  Scenario Outline: The last job goes by the image a night ends with: <why>
    Given the comparison <kept> the new image
    When k8s-patch.yml says what was found of the commit
    Then it succeeds
    And it says the image "<digest>", with "<left>" left

    Examples:
      | why                  | kept     | digest     | left      |
      | the new one is kept  | kept     | sha256:new | after     |
      | the old one stays    | refused  | sha256:old | before    |
