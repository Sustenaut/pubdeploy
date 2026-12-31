Feature: The deploys a person can start, declared for a console and `pubrules jobs`
  pubdeploy's jobs hook answers from a repository's
  pubrules.json and its workflows' texts alone. The shape of a job is pubrules' to check.

  Scenario: A service deployed by k8s-deploy.yml can be deployed again, at main's commit
    Given the deploy block {"version": 2, "namespace": "shop"}
    And "deploy.yml" calls k8s-deploy.yml for "k8s shop"
    When a console asks for the deploys
    Then "deploy-again" is of "shop", by ".github/workflows/deploy.yml", and asks for "commit of main"
    And there are 1 deploys

  Scenario: One run deploys every unit of its lines, so they are one job
    Given the deploy block {"version": 2, "namespace": "shop", "units": {"shop-two": {"namespace": "shop-two"}}}
    And "deploy.yml" calls k8s-deploy.yml for "k8s shop, k8s-two shop-two"
    When a console asks for the deploys
    Then "deploy-again" is of "shop and shop-two", by ".github/workflows/deploy.yml", and asks for "commit of main"

  Scenario: A service whose workflow passes both on can go back, and deploy main again
    Given the deploy block {"version": 2, "namespace": "shop"}
    And "deploy.yml" calls k8s-deploy.yml for "k8s shop", taking a version and the end of the hold
    When a console asks for the deploys
    Then "go-back" is of "shop", by ".github/workflows/deploy.yml", and asks for "commit of ran"
    And "go-back" may start beside a running deploy
    And "deploy-main" is of "shop", by ".github/workflows/deploy.yml", and asks for "commit of main, end_hold of yes"
    And there are 3 deploys

  Scenario Outline: Nobody is offered a way back without a way out: <what>
    Given the deploy block {"version": 2, "namespace": "shop"}
    And "deploy.yml" calls k8s-deploy.yml for "k8s shop", taking a version and the end of the hold, but <what>
    When a console asks for the deploys
    Then there are 1 deploys

    Examples:
      | what                            |
      | end_hold is not taken           |
      | end_hold is taken as text       |
      | the version is taken as a number |
      | end_hold is not handed on       |

  Scenario: A unit that runs releases is deployed at a released version
    Given the deploy block {"version": 2, "namespace": "shop", "from": "release", "workflow": "stage.yml", "release_workflow": "live.yml", "units": {"shop-staging": {"namespace": "shop-staging"}}}
    And "stage.yml" calls k8s-deploy.yml for "k8s-staging shop-staging"
    And "live.yml" calls k8s-deploy-release.yml for "k8s shop"
    When a console asks for the deploys
    Then "deploy-again" is of "shop-staging", by ".github/workflows/stage.yml", and asks for "commit of main"
    And "deploy-live" is of "shop", by ".github/workflows/live.yml", and asks for "version of releases"

  Scenario: A block of an older version is read as the current one
    Given the deploy block {"namespace": "shop"}
    And "deploy.yml" calls k8s-deploy.yml for "k8s shop"
    When a console asks for the deploys
    Then there are 1 deploys

  Scenario: A service that deploys another way has none here
    Given the deploy block {"version": 2, "namespace": "shop"}
    And "deploy.yml" calls no workflow of pubdeploy's
    When a console asks for the deploys
    Then there are 0 deploys

  Scenario: A repository without a deploy block has none
    Given a repository without a deploy block
    When a console asks for the deploys
    Then there are 0 deploys

  Scenario: A block of a version this pubdeploy does not know is refused, not guessed at
    Given the deploy block {"version": 99, "namespace": "shop"}
    When a console asks for the deploys
    Then it fails with "the deploy block is of no version this pubdeploy reads"
