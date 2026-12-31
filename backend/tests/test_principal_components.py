from pathlib import Path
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
def test_essential_r_standardized_mtcars():
    path = Path(__file__).parent / "fixtures" / "mtcars.csv"
    fit, message = _compare(np.loadtxt(path, delimiter=",", skiprows=1))
    assert fit, message
    np.testing.assert_allclose(fit.explained[:2], [0.6007637, 0.2409516], atol=5e-8)
    # Essential R orients PC2 toward lower quarter-mile times.
    np.testing.assert_allclose(
        np.asarray(fit.loadings)[[0, 1, 6]],
        [[-0.3625305, -0.01612440], [0.3739160, -0.04374371], [-0.2004563, 0.46337482]],
        atol=5e-8,
    )


@pytest.mark.reference
def test_standardized_pair_preserves_orientation_across_run_order_and_units():
    data = np.array([[1, 4], [2, 6], [3, 5], [4, 9]])
    fit, message = _compare(data)
    assert fit, message
    assert min(fit.loadings[0]) > 0
    for rows, factors in [([3, 2, 1, 0], [1, 1]), ([0, 1, 2, 3], [0.001, 1000])]:
        changed, message = _compare(data[rows] * factors)
        assert changed, message
        np.testing.assert_allclose(changed.loadings, fit.loadings)
        np.testing.assert_allclose(changed.scores, np.asarray(fit.scores)[rows])


@pytest.mark.reference
def test_setpoint_roundoff_does_not_create_variation_between_runs():
    ph = [7.2] * 7 + [7.200000000000001]
    for other in (np.arange(8), ph[::-1]):
        fit, message = _compare(np.column_stack((ph, other)))
        assert fit is None
        assert message and "constant" in message and "v0" in message


@pytest.mark.reference
@pytest.mark.parametrize("values", [[7.0, 7.01, 7.02, 7.0], [0, 1e-6, 2e-6, 0]])
def test_small_real_variation_is_kept(values):
    fit, message = _compare(np.column_stack((values, [1, 2, 4, 3])))
    assert fit, message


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
        fit.residual_distances, np.linalg.norm(scaled - oracle.project(ncomp=2), axis=1)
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
