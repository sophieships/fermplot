from uuid import UUID

import numpy as np
import pytest

from app.schemas.comparison_pca import PcaRequest, PcaVariable
from app.services.principal_components import principal_components


def _compare(data, **kwargs):
    request = PcaRequest(
        run_ids=[UUID(int=i + 1) for i in range(len(data))],
        variables=[f"v{i}" for i in range(len(data[0]))],
        **kwargs,
    )
    options = {key: PcaVariable(label=key) for key in request.variables}
    values = {
        (str(run), key): value
        for run, row in zip(request.run_ids, data, strict=True)
        for key, value in zip(request.variables, row, strict=True)
    }
    return principal_components(request, options, values, [])


@pytest.mark.reference
def test_smith_tutorial_figures_3_1_and_3_3():
    data = [
        [2.5, 2.4],
        [0.5, 0.7],
        [2.2, 2.9],
        [1.9, 2.2],
        [3.1, 3.0],
        [2.3, 2.7],
        [2, 1.6],
        [1, 1.1],
        [1.5, 1.6],
        [1.1, 0.9],
    ]
    fit, message = _compare(data, scaling="center")
    assert fit, message
    # Smith orients both axes in the opposite direction.
    np.testing.assert_allclose(
        fit.scores[:3],
        [[0.827970186, 0.175115307], [-1.77758033, -0.142857227], [0.992197494, -0.384374989]],
        atol=1e-8,
    )
    np.testing.assert_allclose(
        fit.loadings, [[0.677873399, 0.735178656], [0.735178656, -0.677873399]], atol=1e-8
    )
    np.testing.assert_allclose(fit.projected_differences[0], [0.69, 0.49])


@pytest.mark.reference
def test_scikit_learn_pca_worked_example():
    fit, message = _compare(
        [[-1, -1], [-2, -1], [-3, -2], [1, 1], [2, 1], [3, 2]], scaling="center"
    )
    assert fit, message
    np.testing.assert_allclose(fit.explained, [0.99244, 0.00755], atol=1e-5)


@pytest.mark.reference
def test_default_scaling_and_displacements_match_statsmodels_eigen_decomposition():
    from statsmodels.multivariate.pca import PCA

    data = np.random.default_rng(420).normal(size=(20, 15)) * np.arange(1, 16) + 2
    fit, message = _compare(data)
    assert fit, message
    assert _compare(data)[0] == fit
    scaled = data / data.std(axis=0, ddof=1)
    oracle = PCA(scaled, method="eig", standardize=False, normalize=False)
    axes = np.asarray(oracle.loadings)[:, :2]
    orientation = np.sign(axes[np.argmax(abs(axes), axis=0), [0, 1]])
    np.testing.assert_allclose(fit.loadings, axes * orientation)
    np.testing.assert_allclose(fit.scores, np.asarray(oracle.scores)[:, :2] * orientation)
    np.testing.assert_allclose(
        fit.explained, np.asarray(oracle.eigenvals) / np.asarray(oracle.eigenvals).sum()
    )
    np.testing.assert_allclose(
        np.sum(fit.distance_terms, axis=1), np.sum(np.asarray(oracle.scores)[:, :2] ** 2, axis=1)
    )
    np.testing.assert_allclose(
        fit.projected_differences,
        (oracle.project(ncomp=2) - scaled.mean(axis=0)) * data.std(axis=0, ddof=1),
    )


@pytest.mark.parametrize(
    ("data", "advice"),
    [
        ([[1, 2], [2, 3]], "Add runs"),
        ([[0.1, 1], [0.1, 2], [0.1, 3]], "v0"),
        ([[1, 1], [2, 2], [3, 3]], "independently"),
    ],
)
def test_pca_refuses_uninformative_inputs(data, advice):
    fit, message = _compare(data)
    assert fit is None
    assert message and advice in message
