# Repository instructions

This repo should easily be redeployable with Infrastructure as Code (Terraform) and whenever possible use Terraform for deployment of resources. Use https://github.com/scallighan/maf-harness-workiq/tree/main/terraform as a style guide and also use TF_VAR_* in environment variables like https://github.com/scallighan/maf-harness-workiq/blob/main/terraform/env.sample for any variables. 

When creating agents prefer the python based Microsoft Agent Framework like https://github.com/scallighan/maf-harness-workiq/blob/main/src/workplace_agent/app.py