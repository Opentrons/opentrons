# Opentrons Platform

## Overview

Opentrons makes robots for biologists.

Our mission is to provide the scientific community with a common platform to easily share protocols and reproduce each other's work. Our robots automate experiments that would otherwise be done by hand, allowing our users to spend more time pursuing answers to the 21st century’s most important questions, and less time pipetting.

This repository contains the source code for the Opentrons API and OT App. We'd love for you to to explore, hack, and build upon them!

## Opentrons API

The Opentrons API is a simple framework designed to make writing automated biology lab protocols easy.

We've designed it in a way we hope is accessible to anyone with basic computer and wetlab skills. As a bench scientist, you should be able to code your automated protocols in a way that reads like a lab notebook.

```python
pipette.aspirate(location=trough['A1'], volume=30)
pipette.dispense(location=well_plate['A1'], volume=30)
```

This example tells an Opentrons robot to pipette 30 µL of liquid from a trough to well plate. Learn more here:

- [Documentation](http://docs.opentrons.com/python-api/)
- [Source code](./api)

## Opentrons App

Easily upload a protocol, calibrate positions, and run your experiment from your computer.

- [Download Here](https://opentrons.com/app)
- [Source code](./app)

![The Opentrons App, showing a sortable list of four protocols on the Protocols page. Each entry shows a small map of the OT-2 deck and lists the protocol's name, pipettes and modules used, and when the protocol was updated.](.github/images/opentrons_app.png)

## Opentrons Protocol Designer

Easily create a protocol to run on your robot with this graphical tool.

- [Access Here](https://designer.opentrons.com/)
- [Documentation](https://docs.opentrons.com/protocol-designer/)
- [Source code](./protocol-designer)

## Contributing

We love contributors! To get started working with our codebase, follow the steps in the [development environment setup guide][dev_setup]. And before you submit a pull request, read [the contributing guide][contributing].

For bug reports, contact Opentrons Support at <support@opentrons.com>.

Enjoy!

[dev_setup]: ./DEVELOPMENT.md
[contributing]: ./CONTRIBUTING.md
