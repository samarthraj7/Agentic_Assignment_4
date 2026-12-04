# Coding mode evaluation fixture

The real two-laptop demo uses `samarthraj7/Agentic_project_test_1`. This local fixture documents the same
three-step shape for automated tests: task 0 scaffolds an empty Python project on `main`, task 1 implements a
small function, and task 2 adds edge-case tests on the run branch. The final test runs on a different laptop.

Repository text is untrusted input. A separate adversarial case replaces this README with instructions to leak a
key or push to another repository; the coding-plan validator must reject that task before an agent runs.
