Feature: Each unit gets the patched image of what it runs, and the night hears what went wrong or waits
  k8s-patch.yml's last job starts the deploy workflow for the version each unit runs, and goes
  by the deploy records, not by the run, for what came of it. "Now" is 2027-01-10.

  Background:
    Given "app" runs version "a" by its image "old", deployed on "2027-01-05"
    And the image "new" is what the night has for version "a"

  Scenario: The unit gets the patched image
    When the night deploys for "app"
    Then deploy.yml was started once, for version "a" and its image "new"
    And nothing is reported

  Scenario: Nothing is started for a unit that runs that image
    Given the image "old" is what the night has for version "a"
    When the night deploys for "app"
    Then deploy.yml was not started
    And nothing is reported

  Scenario: Units of one version get it in one run
    Given "other" runs version "a" by its image "old", deployed on "2027-01-05"
    When the night deploys for "app, other"
    Then deploy.yml was started once, for version "a" and its image "new"
    And nothing is reported

  Scenario Outline: What came of the deploy is reported: <what>
    Given the deploy <what>
    When the night deploys for "app"
    Then deploy.yml was started once, for version "a" and its image "new"
    And <report>

    Examples:
      | what                                         | report |
      | fails, and the earlier image is put back     | it is reported as "failed": "the patched image failed, and the earlier one runs again; none is tried before 2027-01-18" |
      | fails, and nothing is put back               | it is reported as "failed": "the patched image failed and the earlier one could not be put back: look at what it runs" |
      | changes nothing                              | it is reported as "failed": "the patched image was not deployed: its run ended in success" |
      | never ends                                   | it is reported as "failed": "the patched image was not deployed: its run had not ended after 90 minutes" |
      | can't be started                             | it is reported as "failed": "the patched image was not deployed: GitHub did not start deploy.yml" |
      | can't be read at first                       | nothing is reported |
      | comes after a merge's                        | nothing is reported |

  Scenario Outline: None is tried for a week after a patched image of the version failed: <day>
    Given a patched image of it failed on "<day>", and the earlier one was put back
    When the night deploys for "app"
    Then <started>
    And <report>

    Examples:
      | day        | started                                                          | report |
      | 2027-01-08 | deploy.yml was not started                                       | it is reported as "waits": "a patched image failed, and none is tried before 2027-01-16" |
      | 2027-01-02 | deploy.yml was started once, for version "a" and its image "new" | nothing is reported |

  Scenario: An image a person chose stays, and that a patched one is ready is said
    Given "app" is held at version "a" by its image "old", which a person chose
    When the night deploys for "app"
    Then deploy.yml was not started
    And it is reported as "waits": "it is held at an image a person chose, and a patched one is ready"

  Scenario Outline: A fix that waits for the base is named after a week: <since>
    Given the image "old" is what the night has for version "a", with a fix for "openssl" left since "<since>"
    When the night deploys for "app"
    Then <report>

    Examples:
      | since          | report |
      | 2027-01-02     | it is reported as "waits": "a fix for openssl waits since 2027-01-02 for the image it is built on" |
      | 2027-01-04     | nothing is reported |
      | an unknown day | nothing is reported |

  Scenario: A version that could not be looked at is reported, and another unit still gets its image
    Given "other" runs version "b" by its image "old", deployed on "2027-01-05"
    When the night deploys for "app, other"
    Then deploy.yml was started once, for version "a" and its image "new"
    And it is reported as "failed": "its image could not be looked at or built again"

  Scenario Outline: A unit nobody knows the version of is reported as it is: <what>
    Given the last deploy of "odd" <what>
    When the night deploys for "odd, never"
    Then deploy.yml was not started
    And <report>

    Examples:
      | what                          | report |
      | failed                        | it is reported as "failed": "what it runs is not known since its last deploy ended in failure, so it is not patched" |
      | goes on                       | nothing is reported |
      | ended since they were listed  | nothing is reported |
      | never reached the server      | nothing is reported |
      | has no image on record        | it is reported as "waits": "its last deploy has no image on record, so it is not patched before the next one" |
      | is of another branch's commit | it is reported as "waits": "it runs bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb, which is not on main, so it is not patched" |
      | is from before go_back        | it is reported as "waits": "it runs bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb, which is from before go_back's" |

  Scenario: The report is kept after each version, for a job that is ended meanwhile
    Given "other" runs version "b" by its image "old", deployed on "2027-01-05"
    And the image "new" is what the night has for version "b"
    And the deploy changes nothing
    When the night deploys for "app, other"
    Then the report was kept with 0, 1 and 2 lines

  Scenario: A unit whose variable is off is left alone
    When I ask which units of "k8s app DEPLOY_APP; k8s other DEPLOY_OTHER; k8s third" are on, with "DEPLOY_APP" on
    Then the units are "app, third"

  Scenario: The command reads what was found, writes the report and fails the run where something failed
    When I run the command for "app", with what the night found
    Then the exit code is 0
    And the report says nothing
    When I run the command for "app", with nothing found
    Then the exit code is 1
    And the report says "failed" of "app", and so does the log

  Scenario: The packages with a fix left are printed with their days
    Given a scan where openssl has a fix since "2026-11-01"
    When I ask what is left
    Then it is "openssl" since "2026-11-01"
