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
